from math import pi
from types import SimpleNamespace

import numpy as np
import pytest

from opensquirrel import CNOT, CR, CRk, H, I, Rn, Ry, X
from opensquirrel.ir import Axis, Gate
from opensquirrel.ir.semantics import ControlledGateSemantic
from opensquirrel.ir.semantics.bsr import BsrFullParams
from opensquirrel.ir.two_qubit_gate import TwoQubitGate
from opensquirrel.reader import LibQasmParser


def test_simple() -> None:
    circuit = LibQasmParser().circuit_from_string(
        """
version 3.0

qubit[2] q

H q[0]
I q[0]
Ry(1.234) q[1]
CNOT q[0], q[1]
CR(5.123) q[1], q[0]
CRk(23) q[0], q[1]
""",
    )

    assert circuit.qubit_register_size == 2
    assert circuit.qubit_register_name == "q"
    assert circuit.ir.statements == [H(0), I(0), Ry(1, 1.234), CNOT(0, 1), CR(1, 0, 5.123), CRk(0, 1, 23)]


@pytest.mark.parametrize("comment", ["// ignored", "/* ignored\nacross multiple lines */"])
def test_comments_are_ignored(comment: str) -> None:
    circuit = LibQasmParser().circuit_from_string(
        f"""{comment}
version 3.0 {comment}
{comment}
qubit[2] q {comment}
bit[2] b {comment}
{comment}
init q {comment}
H q {comment}
{comment}
X q[1] {comment}
barrier q {comment}
b = measure q {comment}
{comment}"""
    )
    expected = LibQasmParser().circuit_from_string(
        """version 3.0
qubit[2] q
bit[2] b
init q
H q
X q[1]
barrier q
b = measure q
"""
    )

    assert circuit.ir.statements == expected.ir.statements
    assert str(circuit) == str(expected)


@pytest.mark.parametrize("comment", ["// ignored", "/* ignored\nacross multiple lines */"])
def test_comments_without_instructions(comment: str) -> None:
    circuit = LibQasmParser().circuit_from_string(f"{comment}\nversion 3.0\n{comment}")

    assert circuit.ir.statements == []
    assert str(circuit) == "version 3.0\n"


def test_parse_instructions() -> None:
    circuit = LibQasmParser().circuit_from_string(
        """
        version 3.0

        qubit[2] q
        bit[2] b

        // Initialization
        init q

        // Control instructions
        barrier q
        wait(5) q

        // Single-qubit instructions
        I q[0]
        H q[0]
        X q[0]
        X90 q[0]
        mX90 q[0]
        Y q[0]
        Y90 q[0]
        mY90 q[0]
        Z q[0]
        Z90 q[0]
        mZ90 q[0]
        S q[0]
        Sdag q[0]
        T q[0]
        Tdag q[0]
        Rn(1,0,0,pi/2,pi/4) q[0]
        Rx(pi/2) q[0]
        Ry(pi/2) q[0]
        Rz(tau) q[0]
        U(1,2,3) q[0]

        // Reset instruction
        reset q

        // Measurement instruction (mid-circuit)
        b = measure q

        // Two-qubit instructions
        CNOT q[0], q[1]
        CR(pi/2) q[0], q[1]
        CRk(2) q[0], q[1]
        CV q[0], q[1]
        CY q[0], q[1]
        CZ q[0], q[1]
        DCNOT q[0], q[1]
        ECR q[0], q[1]
        InvSqrtSWAP q[0], q[1]
        ISWAP q[0], q[1]
        M q[0], q[1]
        MS q[0], q[1]
        SqrtISWAP q[0], q[1]
        SqrtSWAP q[0], q[1]
        SWAP q[0], q[1]

        // Measurement instruction (final)
        b = measure q
        """,
    )
    assert (
        str(circuit)
        == """version 3.0

qubit[2] q
bit[2] b

init q[0]
init q[1]
barrier q[0]
barrier q[1]
wait(5) q[0]
wait(5) q[1]
I q[0]
H q[0]
X q[0]
X90 q[0]
mX90 q[0]
Y q[0]
Y90 q[0]
mY90 q[0]
Z q[0]
Z90 q[0]
mZ90 q[0]
S q[0]
Sdag q[0]
T q[0]
Tdag q[0]
Rn(1.0, 0.0, 0.0, 1.5707963, 0.78539816) q[0]
Rx(1.5707963) q[0]
Ry(1.5707963) q[0]
Rz(0.0) q[0]
U(1.0, 2.0, 3.0) q[0]
reset q[0]
reset q[1]
b[0] = measure q[0]
b[1] = measure q[1]
CNOT q[0], q[1]
CR(1.5707963) q[0], q[1]
CRk(2) q[0], q[1]
CV q[0], q[1]
CY q[0], q[1]
CZ q[0], q[1]
DCNOT q[0], q[1]
ECR q[0], q[1]
InvSqrtSWAP q[0], q[1]
ISWAP q[0], q[1]
M q[0], q[1]
MS q[0], q[1]
SqrtISWAP q[0], q[1]
SqrtSWAP q[0], q[1]
SWAP q[0], q[1]
b[0] = measure q[0]
b[1] = measure q[1]
"""
    )


def test_parse_parameterized_measurement() -> None:
    circuit = LibQasmParser().circuit_from_string(
        """
        version 3.0

        qubit[4] q
        bit[4] b

        b[0] = measure(0,0,1) q[0]
        b[0,1,3] = measure(1,0,0) q[1:3]
        """,
    )
    assert (
        str(circuit)
        == """version 3.0

qubit[4] q
bit[4] b

b[0] = measure q[0]
b[0] = measure(1.0, 0.0, 0.0) q[1]
b[1] = measure(1.0, 0.0, 0.0) q[2]
b[3] = measure(1.0, 0.0, 0.0) q[3]
"""
    )


def test_parse_measurement_aliases() -> None:
    circuit = LibQasmParser().circuit_from_string(
        """
        version 3.0

        qubit[3] q
        bit[3] b

        b[0] = measureX q[0]
        b[1] = measureY q[1]
        b[2] = measureZ q[2]
        """,
    )
    assert (
        str(circuit)
        == """version 3.0

qubit[3] q
bit[3] b

b[0] = measure(1.0, 0.0, 0.0) q[0]
b[1] = measure(0.0, 1.0, 0.0) q[1]
b[2] = measure q[2]
"""
    )


def test_sgmq() -> None:
    circuit = LibQasmParser().circuit_from_string(
        """
version 3.0

qubit[20] q

H q[5:9]
X q[13,17]
CRk(23) q[0, 3], q[1, 4]
""",
    )

    assert circuit.qubit_register_size == 20
    assert circuit.qubit_register_name == "q"
    assert circuit.ir.statements == [
        H(5),
        H(6),
        H(7),
        H(8),
        H(9),
        X(13),
        X(17),
        CRk(0, 1, 23),
        CRk(3, 4, 23),
    ]


def test_error() -> None:
    with pytest.raises(
        IOError,
        match=r"Error at <unknown file name>:1:30..31: failed to resolve variable 'q'",
    ):
        LibQasmParser().circuit_from_string("version 3.0; qubit[20] qu; H q[5]")


@pytest.mark.parametrize(
    ("circuit_string", "expected_output"),
    [
        (
            "version 3.0\nqubit q\n",
            "version 3.0\n\nqubit[1] q\n",
        ),
        (
            "version 3.0\nqubit q\nbit b\n",
            "version 3.0\n\nqubit[1] q\nbit[1] b\n",
        ),
        (
            "version 3.0\nbit b\n",
            "version 3.0\n\nbit[1] b\n",
        ),
        (
            "version 3.0",
            "version 3.0\n",
        ),
        (
            "version 3.0; qubit q",
            "version 3.0\n\nqubit[1] q\n",
        ),
        (
            "version 3.0; qubit q; bit b",
            "version 3.0\n\nqubit[1] q\nbit[1] b\n",
        ),
        (
            "version 3.0; bit b",
            "version 3.0\n\nbit[1] b\n",
        ),
    ],
    ids=[
        "only_qubit",
        "qubit_and_bit",
        "only_bit",
        "empty_declaration",
        "semicolon_qubit",
        "semicolon_qubit_and_bit",
        "semicolon_bit",
    ],
)
def test_simplest(circuit_string: str, expected_output: str) -> None:
    circuit = LibQasmParser().circuit_from_string(circuit_string)
    assert str(circuit) == expected_output


@pytest.mark.parametrize(
    ("circuit_string", "expected_result"),
    [
        (
            "version 3.0; qubit q; inv.X q",
            [Rn(qubit=0, nx=1, ny=0, nz=0, theta=pi * -1, phi=pi / 2 * -1)],
        ),
        (
            "version 3.0; qubit q; inv.inv.X q",
            [X(qubit=0)],
        ),
        (
            "version 3.0; qubit q; pow(2).Rx(pi) q",
            [Rn(qubit=0, nx=1, ny=0, nz=0, theta=pi * 2, phi=0)],
        ),
        (
            "version 3.0; qubit q; pow(2).inv.X q",
            [Rn(qubit=0, nx=1, ny=0, nz=0, theta=pi * -2, phi=pi / 2 * -2)],
        ),
        (
            "version 3.0; qubit[2] q; ctrl.pow(2).inv.X q[0], q[1]",
            [
                TwoQubitGate(
                    0,
                    1,
                    gate_semantic=ControlledGateSemantic(
                        BsrFullParams(
                            axis=Axis(np.asarray([1.0, 0.0, 0.0], dtype=np.float64)), angle=pi * -2, phase=pi / 2 * -2
                        )
                    ),
                )
            ],
        ),
    ],
    ids=["inv_X", "inv_inv_X", "pow_2_Rx", "pow_2_inv_X", "ctrl_pow_2_inv_X"],
)
def test_gate_modifiers(circuit_string: str, expected_result: list[Gate]) -> None:
    circuit = LibQasmParser().circuit_from_string(circuit_string)
    assert circuit.ir.statements == expected_result


def test_ast_literal_to_ir_literal_unrecognized_type() -> None:
    with pytest.raises(TypeError, match="unrecognized type"):
        LibQasmParser._ast_literal_to_ir_literal("not a literal")  # ty: ignore[invalid-argument-type]


def test_ast_literal_to_ir_literal_none() -> None:
    assert LibQasmParser._ast_literal_to_ir_literal(None) is None


def test_type_of_plain_value() -> None:
    assert LibQasmParser._type_of(42) is int


def test_size_of_plain_value() -> None:
    assert LibQasmParser._size_of(42) == 1


def test_get_instruction_operands_not_a_qubit() -> None:
    instruction = SimpleNamespace(operands=[42])
    with pytest.raises(TypeError, match="argument 42 is not of qubit type"):
        LibQasmParser()._get_instruction_operands(instruction)  # ty: ignore[invalid-argument-type]


def test_get_expanded_measure_args_neither_qubit_nor_bit() -> None:
    instruction = SimpleNamespace(operands=[42])
    with pytest.raises(TypeError, match="argument 42 is neither of qubit nor bit type"):
        LibQasmParser()._get_expanded_measure_args(instruction)  # ty: ignore[invalid-argument-type]
