"""Base classes for instruction providers, which depend only on the contract records.

A provider's values live in four spaces: ``r`` is its register file, ``u`` its temporaries,
``c`` constants and ``m`` the memory its instructions are fetched from. Offsets and widths count
bytes.
"""

from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import ClassVar

from . import Access, Address, Instruction, Op, Opcode as O, Site, Span, Value

__all__ = ["Builder", "Provider", "Truncated", "const", "part"]

_COMPARISONS = frozenset((O.INT_EQUAL, O.INT_NOTEQUAL, O.INT_LESS, O.INT_LESSEQUAL, O.INT_CARRY))


def _facts(cls, **limits):
    """Require the positive integer class attributes a subclass has to declare."""
    for fact, choices in limits.items():
        value = getattr(cls, fact, None)
        valid = isinstance(value, int) and not isinstance(value, bool) and value >= 1
        if not valid or (choices and value not in choices):
            raise TypeError(f"{cls.__name__} needs a valid {fact}")


class Truncated(ValueError):
    """The bytes supplied end before the instruction does. A consumer asks again with more."""


def const(value, width=1, origins=()):
    """A constant of ``width`` bytes, with the addresses its bytes were fetched from."""
    return Value("c", value % (1 << (8 * width)), width, origins)


def part(value, index):
    """One byte of a value, counted from its least significant."""
    if value.space == "c":
        return const(value.offset >> (8 * index), 1)
    return Value(value.space, value.offset + index, 1, ())


class Provider(ABC):
    """The instruction set of one CPU.

    A subclass declares its facts as class attributes and implements ``effects`` as a static
    method. It is stateless, so the class and its instances answer alike.
    """

    #: The CPU name of a snapshot's scope.
    name: ClassVar[str]
    #: The size of register space ``r``.
    register_bytes: ClassVar[int]
    #: The bytes a consumer first supplies to decode one instruction. A provider whose
    #: instructions can be longer raises ``Truncated`` to be given more.
    fetch_bytes: ClassVar[int]
    #: The width of an address in memory space ``m``.
    address_bits: ClassVar[int]
    #: Whether a temporary's offset numbers it, and is not its first byte.
    scalar_temporaries: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if not isinstance(getattr(cls, "name", None), str) or not cls.name:
            raise TypeError(f"{cls.__name__} needs a name")
        _facts(cls, register_bytes=(), fetch_bytes=(), address_bits=(8, 16, 24, 32, 64))
        if cls.fetch_bytes > 1 << cls.address_bits:
            raise TypeError(f"{cls.__name__} fetches more than its address space")

    @staticmethod
    @abstractmethod
    def effects(site: Site, data: bytes) -> Instruction:
        """The instruction at ``site``, whose encoding starts ``data``."""


class Builder:
    """Consume the bytes of one instruction, then collect its operations and accesses.

    A subclass declares ``address_bits`` and ``pointer_bytes``, the width of the value that holds
    an address, and adds its CPU's operand decoding and stack discipline. ``byte_order`` is the
    order of a value of several bytes in memory.
    """

    address_bits: ClassVar[int]
    pointer_bytes: ClassVar[int]
    byte_order: ClassVar[str] = "little"

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        _facts(cls, address_bits=(), pointer_bytes=(1, 2, 4, 8))
        if 8 * cls.pointer_bytes < cls.address_bits:
            raise TypeError(f"{cls.__name__} has a pointer narrower than its addresses")
        if cls.byte_order not in ("little", "big"):
            raise TypeError(f"{cls.__name__} needs a valid byte_order")

    def __init__(self, site, data):
        self.site = site
        self.data = data
        self.size = 0
        self.inline = 0
        self.ops = []
        self.accesses = []
        self.temps = 0

    @property
    def modulus(self):
        return 1 << self.address_bits

    @property
    def fall(self):
        """The address after the bytes consumed so far and the inline data that follows them."""
        return (self.site.pc.offset + self.size + self.inline) % self.modulus

    def peek(self, index):
        """A byte of the inline data after the bytes fetched so far, which stays unfetched."""
        if self.size + index >= len(self.data):
            raise Truncated("truncated instruction")
        return self.data[self.size + index]

    def fetch(self, role="operand"):
        """The next instruction byte as a constant that keeps its address."""
        if self.inline:
            raise ValueError("fetch after inline data")
        self.peek(0)
        at = Address(self.site.pc.space, self.fall)
        address = const(at.offset, self.pointer_bytes)
        self.accesses.append(Access(0, self.size, "fetch", role, 1, address, self.modulus, at))
        self.size += 1
        return const(self.data[self.size - 1], 1, (at,))

    def finish(self, transfer=None):
        """The instruction, which falls through unless ``transfer`` ends it. Its spans cover
        ``inline`` bytes of data after the fetched ones."""
        pc = self.site.pc
        length = self.size + self.inline
        spans = (Span(pc, min(length, self.modulus - pc.offset)),)
        if pc.offset + length > self.modulus:
            spans += (Span(Address(pc.space, 0), self.fall),)
        last = transfer or Op(O.BRANCH, (), aux=self.fall)
        return Instruction(self.site, spans, (*self.ops, last), tuple(self.accesses))

    def temp(self, width=1):
        self.temps += width
        return Value("u", self.temps - width, width, ())

    def op(self, opcode, left, right=None, *, dst=None):
        """Append an operation. An integer ``right`` is a constant as wide as ``left``. Without
        ``dst`` the result is a new temporary: a byte for a comparison, else as wide as ``left``."""
        if isinstance(right, int):
            right = const(right, left.width)
        if dst is None:
            dst = self.temp(1 if opcode in _COMPARISONS else left.width)
        self.ops.append(Op(opcode, (left,) if right is None else (left, right), dst))
        return dst

    def move(self, dst, src):
        self.op(O.COPY, src, dst=dst)

    def zext(self, value, width=None):
        """A value widened with zeros, by default to a pointer. A constant stays one."""
        width = width or self.pointer_bytes
        if value.space == "c":
            return const(value.offset, width)
        if value.width == width:
            return value
        return self.op(O.INT_ZEXT, value, dst=self.temp(width))

    def add(self, left, right, width=None):
        """A sum, as wide as ``left`` unless ``width`` is given. Constants fold."""
        if left.space == "c" and (isinstance(right, int) or right.space == "c"):
            addend = right if isinstance(right, int) else right.offset
            return const(left.offset + addend, width or left.width)
        return self.op(O.INT_ADD, left, right, dst=self.temp(width) if width else None)

    def adjust(self, value, delta):
        """Add a constant to a register."""
        self.op(O.INT_ADD, value, delta, dst=value)

    def load(self, address, role="data", width=1):
        """A value read from memory a byte at a time, in the builder's byte order."""
        value = self.temp(width)
        self._transfer("read", address, value, role)
        return value

    def store(self, address, value, role="data"):
        """Write a value to memory a byte at a time, in the builder's byte order."""
        self._transfer("write", address, value, role)

    def _transfer(self, direction, address, value, role):
        for i in range(value.width):
            index = i if self.byte_order == "little" else value.width - 1 - i
            self.bus(direction, self.add(address, i) if i else address, part(value, index), role)

    def mask(self, value, bits):
        return self.op(O.INT_AND, value, bits)

    def shift(self, value, count):
        """Shift left by a constant, right where it is negative."""
        if not count:
            return value
        return self.op(O.INT_LEFT if count > 0 else O.INT_RIGHT, value, const(abs(count)))

    def join(self, first, *rest):
        for value in rest:
            first = self.op(O.INT_OR, first, value)
        return first

    @contextmanager
    def unless(self, flag):
        """Skip the operations appended in the body where ``flag`` is nonzero. A temporary the
        body assigns is undefined after it."""
        at = len(self.ops)
        self.ops.append(None)
        yield
        if len(self.ops) == at + 1:
            del self.ops[at]
        else:
            self.ops[at] = Op(O.SKIP, (flag,), aux=len(self.ops) - at - 1)

    def repeat(self, flag):
        """Suspend the instruction where ``flag`` is nonzero, to resume at its own address."""
        self.ops.append(Op(O.REPEAT, (flag,)))

    def bus(
        self, direction, address, value, role="data", *, base=None, index=None
    ):  # pylint: disable=too-many-arguments
        """Read ``value`` from one byte of the bus, or write it there.

        A constant address is by default its own memory ``base``.
        """
        at = len(self.ops)
        if base is None and address.space == "c":
            base = Address("m", address.offset)
        self.accesses.append(
            Access(
                at, 0 if at else self.size, direction, role, 1, address, self.modulus, base, index
            )
        )
        if direction == "read":
            self.ops.append(Op(O.LOAD, (address,), value))
        else:
            self.ops.append(Op(O.STORE, (address, value)))
