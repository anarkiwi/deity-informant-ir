"""Base classes for instruction providers, which depend only on the contract records.

A provider's values live in four spaces: ``r`` is its register file, ``u`` its temporaries,
``c`` constants and ``m`` the memory its instructions are fetched from. Offsets and widths count
bytes.
"""

from abc import ABC, abstractmethod
from typing import ClassVar

from . import Access, Address, Instruction, Op, Opcode as O, Site, Span, Value

__all__ = ["Builder", "Provider", "const"]

_COMPARISONS = frozenset((O.INT_EQUAL, O.INT_NOTEQUAL, O.INT_LESS, O.INT_LESSEQUAL, O.INT_CARRY))


def _facts(cls, **limits):
    """Require the positive integer class attributes a subclass has to declare."""
    for fact, choices in limits.items():
        value = getattr(cls, fact, None)
        valid = isinstance(value, int) and not isinstance(value, bool) and value >= 1
        if not valid or (choices and value not in choices):
            raise TypeError(f"{cls.__name__} needs a valid {fact}")


def const(value, width=1, origins=()):
    """A constant of ``width`` bytes, with the addresses its bytes were fetched from."""
    return Value("c", value % (1 << (8 * width)), width, origins)


class Provider(ABC):
    """The instruction set of one CPU.

    A subclass declares its facts as class attributes and implements ``effects`` as a static
    method. It is stateless, so the class and its instances answer alike.
    """

    #: The CPU name of a snapshot's scope.
    name: ClassVar[str]
    #: The size of register space ``r``.
    register_bytes: ClassVar[int]
    #: The bytes a consumer supplies to decode one instruction, its longest encoding.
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
    an address, and adds its CPU's operand decoding, byte order and stack discipline.
    """

    address_bits: ClassVar[int]
    pointer_bytes: ClassVar[int]

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        _facts(cls, address_bits=(), pointer_bytes=(1, 2, 4, 8))
        if 8 * cls.pointer_bytes < cls.address_bits:
            raise TypeError(f"{cls.__name__} has a pointer narrower than its addresses")

    def __init__(self, site, data):
        self.site = site
        self.data = data
        self.size = 0
        self.ops = []
        self.accesses = []
        self.temps = 0

    @property
    def modulus(self):
        return 1 << self.address_bits

    @property
    def fall(self):
        """The address after the bytes consumed so far."""
        return (self.site.pc.offset + self.size) % self.modulus

    def fetch(self, role="operand"):
        """The next instruction byte as a constant that keeps its address."""
        if self.size == len(self.data):
            raise ValueError("truncated instruction")
        at = Address(self.site.pc.space, self.fall)
        address = const(at.offset, self.pointer_bytes)
        self.accesses.append(Access(0, self.size, "fetch", role, 1, address, self.modulus, at))
        self.size += 1
        return const(self.data[self.size - 1], 1, (at,))

    def finish(self, transfer=None):
        """The instruction, which falls through unless ``transfer`` ends it."""
        pc = self.site.pc
        spans = (Span(pc, min(self.size, self.modulus - pc.offset)),)
        if pc.offset + self.size > self.modulus:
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
