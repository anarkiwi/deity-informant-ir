"""Conformance of an instruction provider to the contract, for a provider's own tests.

from deity_informant_ir.testing import conform

def test_conformance():
    assert conform(Cpu, encodings())["STORE"]
"""

from collections import Counter

from . import Address, Site
from .provider import Provider, Truncated, _facts
from .reference import check, step

__all__ = ["conform"]


def _site(provider, pc):
    return Site(Address("m", pc % (1 << provider.address_bits)), "conformance", 3)


def _quiet(_access, _address, value=0):
    return value


def _one(provider, pc, data):
    """Check one encoding at ``pc`` and return its checked instruction."""
    site = _site(provider, pc)
    instruction = provider.effects(site, data)
    if instruction != provider.effects(site, bytes(data)) or instruction.site != site:
        raise AssertionError(f"effects of {data.hex()} are not a function of site and bytes")
    if instruction != provider.effects(site, data + b"\xff\x00\xff"):
        raise AssertionError(f"bytes after {data.hex()} change its effects")
    block = check(instruction, data, provider)
    if sum(span.length for span in instruction.bytes) != len(data):
        raise AssertionError(f"{data.hex()} is not exactly one instruction")
    for size in {*range(len(block.code)), len(data) - 1}:
        try:
            provider.effects(site, data[:size])
        except Truncated:
            continue
        raise AssertionError(f"{data[:size].hex()} of {data.hex()} is not truncated")
    modulus = 1 << provider.address_bits
    target, complete = step(block, bytearray(provider.register_bytes), _quiet, modulus)
    if not 0 <= target < modulus or complete not in (True, False):
        raise AssertionError(f"{data.hex()} leaves the address space")
    return block


def conform(provider, encodings) -> Counter:
    """Check a provider on ``encodings``, each the exact bytes of one instruction or a pair of
    its address and those bytes. The result counts the opcodes of the operations seen.

    The class facts are valid. Effects depend on the site and the instruction's own bytes
    alone and keep the site. Spans are contiguous, also where they wrap at the end of the
    address space, and cover the fetched bytes and inline data. Each bus operation has one
    byte-wide access, temporaries are assigned before they are read, registers lie within the
    register file, the last operation transfers and nothing follows an unconditional transfer
    but the end of a skip. Every shorter input raises ``Truncated``. The reference executes
    every operation.
    """
    kind = provider if isinstance(provider, type) else type(provider)
    if not issubclass(kind, Provider) or not isinstance(kind.name, str) or not kind.name:
        raise AssertionError("expected a named Provider")
    _facts(kind, register_bytes=(), fetch_bytes=(), address_bits=(8, 16, 24, 32, 64))
    seen = Counter()
    for item in encodings:
        pc, data = (0, item) if isinstance(item, (bytes, bytearray)) else item
        data = bytes(data)
        block = _one(provider, pc, data)
        _one(provider, -1, data)
        seen.update(op.opcode.value for op in block.instruction.operations)
    if not seen:
        raise AssertionError("no encodings")
    return seen
