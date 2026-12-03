from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from itertools import filterfalse
from typing import TYPE_CHECKING, Any, ClassVar, cast, overload

import cqasm.v3x as cqasm
import cqasm.v3x.types as cqasm_types
import cqasm.v3x.values as cqasm_values

from opensquirrel.circuit import Circuit
from opensquirrel.default_gate_modifiers import ControlGateModifier, InverseGateModifier, PowerGateModifier
from opensquirrel.default_instructions import default_control_instruction_set, default_gate_set, default_non_unitary_set
from opensquirrel.ir import (
    IR,
    AsmDeclaration,
    Bit,
    ControlInstruction,
    Float,
    Gate,
    Int,
    NonUnitary,
    Qubit,
    Statement,
)
from opensquirrel.register_manager import (
    BitRegister,
    BitRegistry,
    QubitRegister,
    QubitRegistry,
    RegisterManager,
    Registry,
)

if TYPE_CHECKING:
    from opensquirrel.ir.single_qubit_gate import SingleQubitGate


class LibQasmParser:
    _MEASURE_ALIASES: ClassVar[dict[str, list[Float]]] = {
        "measureX": [Float(1), Float(0), Float(0)],
        "measureY": [Float(0), Float(1), Float(0)],
        "measureZ": [Float(0), Float(0), Float(1)],
    }

    def __init__(self) -> None:
        self.ir = IR()

    @staticmethod
    def _ast_literal_to_ir_literal(
        ast_literal: cqasm_values.ConstInt | cqasm_values.ConstFloat | None,
    ) -> Int | Float | None:
        if type(ast_literal) not in [cqasm_values.ConstInt, cqasm_values.ConstFloat, type(None)]:
            msg = f"unrecognized type {type(ast_literal)!r}"
            raise TypeError(msg)
        if isinstance(ast_literal, cqasm_values.ConstInt):
            return Int(ast_literal.value)
        if isinstance(ast_literal, cqasm_values.ConstFloat):
            return Float(ast_literal.value)
        return None

    @staticmethod
    def _type_of(ast_expression: Any) -> type:
        if isinstance(ast_expression, cqasm.semantic.Variable):
            return type(ast_expression.typ)
        if isinstance(ast_expression, (cqasm.values.IndexRef, cqasm.values.VariableRef)):
            return type(ast_expression.variable.typ)
        return type(ast_expression)

    @staticmethod
    def _size_of(ast_expression: Any) -> int:
        if isinstance(ast_expression, cqasm_values.IndexRef):
            return len(ast_expression.indices)
        if isinstance(ast_expression, cqasm_values.VariableRef):
            return int(ast_expression.variable.typ.size)
        return 1

    @staticmethod
    def _is_qubit_type(ast_expression: Any) -> bool:
        ast_type = LibQasmParser._type_of(ast_expression)
        return bool(ast_type == cqasm_types.Qubit or ast_type == cqasm_types.QubitArray)

    @staticmethod
    def _is_bit_type(ast_expression: Any) -> bool:
        ast_type = LibQasmParser._type_of(ast_expression)
        return bool(ast_type == cqasm_types.Bit or ast_type == cqasm_types.BitArray)

    @staticmethod
    def _is_gate_instruction(ast_node: Any) -> bool:
        return isinstance(ast_node, cqasm.semantic.GateInstruction)

    @staticmethod
    def _is_non_gate_instruction(ast_node: Any) -> bool:
        return isinstance(ast_node, cqasm.semantic.NonGateInstruction)

    @staticmethod
    def _is_asm_declaration(ast_node: Any) -> bool:
        return isinstance(ast_node, cqasm.semantic.AsmDeclaration)

    @staticmethod
    def _is_comment(ast_node: Any) -> bool:
        return isinstance(ast_node, cqasm.semantic.Comment)

    def _get_qubits(self, ast_qubit_expression: cqasm_values.VariableRef | cqasm_values.IndexRef) -> list[Qubit]:
        ret = []
        qubit_register = self.register_manager.get_qubit_register(ast_qubit_expression.variable.name)
        if isinstance(ast_qubit_expression, cqasm.values.VariableRef):
            index_first = qubit_register.virtual_zero_index
            index_last = index_first + qubit_register.size
            ret = [Qubit(index) for index in range(index_first, index_last)]
        if isinstance(ast_qubit_expression, cqasm.values.IndexRef):
            int_indices = [int(i.value) for i in ast_qubit_expression.indices]
            indices = [qubit_register.virtual_zero_index + i for i in int_indices]
            ret = [Qubit(index) for index in indices]
        return ret

    def _get_bits(self, ast_bit_expression: cqasm_values.VariableRef | cqasm_values.IndexRef) -> list[Bit]:
        ret = []
        bit_register = self.register_manager.get_bit_register(ast_bit_expression.variable.name)
        if isinstance(ast_bit_expression, cqasm.values.VariableRef):
            index_first = bit_register.virtual_zero_index
            index_last = index_first + bit_register.size
            ret = [Bit(index) for index in range(index_first, index_last)]
        if isinstance(ast_bit_expression, cqasm.values.IndexRef):
            int_indices = [int(i.value) for i in ast_bit_expression.indices]
            indices = [bit_register.virtual_zero_index + i for i in int_indices]
            ret = [Bit(index) for index in indices]
        return ret

    def _get_instruction_operands(self, instruction: cqasm.semantic.Instruction) -> list[list[Any]]:
        """Get the list of lists of operands of an instruction.
        Notice that an instruction just has a list of operands. The outer list is needed to support SGMQ.
        For example, for CNOT q[0, 1] q[2, 3], this function returns [[Qubit(0), Qubit(1)], [Qubit(2), Qubit(3)]].
        """
        ret: list[list[Any]] = []
        for operand in instruction.operands:  # ty: ignore[missing-attribute]
            if self._is_qubit_type(operand):
                ret.append(self._get_qubits(operand))
            else:
                msg = f"argument {operand!r} is not of qubit type"
                raise TypeError(msg)
        return ret

    @classmethod
    def _get_named_gate_parameters(cls, gate: cqasm.semantic.Gate) -> Any:
        """Get the parameters of a named gate.
        Notice the input gate can be a composition of gate modifiers acting on a named gate.
        """
        if gate.name in ["inv", "pow", "ctrl"]:
            return cls._get_named_gate_parameters(gate.gate)
        return [cls._ast_literal_to_ir_literal(parameter) for parameter in gate.parameters]

    def _get_expanded_instruction_args(self, instruction: cqasm.semantic.Instruction) -> list[tuple[Any, ...]]:
        """Construct a list with a list of qubits and a list of parameters, then return a zip of both lists.
        For example, for CRk(2) q[0, 1] q[2, 3], this function:
        1. constructs the list with a list of qubits [[Qubit(0), Qubit(1)], [Qubit(2), Qubit(3)]],
        2. appends the list of parameters [[Int(2)], [Int(2)]],
        3. zips the whole list and returns [(Qubit(0), Qubit(2), Int(2)), (Qubit(1), Qubit(3), Int(2))]
        """
        extended_operands = self._get_instruction_operands(instruction)
        if isinstance(instruction, cqasm.semantic.GateInstruction):
            gate_parameters = self._get_named_gate_parameters(instruction.gate)
        else:
            gate_parameters = [self._ast_literal_to_ir_literal(parameter) for parameter in instruction.parameters]  # ty: ignore[missing-attribute]
        if gate_parameters:
            number_of_operands = len(extended_operands[0])
            extended_gate_parameters = [gate_parameters] * number_of_operands
            return [
                (*operands, *parameters)
                for operands, parameters in zip(
                    zip(*extended_operands, strict=False), extended_gate_parameters, strict=False
                )
            ]
        return list(zip(*extended_operands, strict=False))

    def _get_expanded_measure_args(self, instruction: cqasm.semantic.NonGateInstruction) -> list[tuple[Any, ...]]:
        """Construct a list with a list of bits and a list of qubits, then return a zip of both lists.
        For example: [(Qubit(0), Bit(0)), (Qubit(1), Bit(1))], for non-parameterized measurement,
        or [(Qubit(0), Bit(0), [Int(1), Int(0), Int(0)]), (Qubit(1), Bit(1), [Int(1), Int(0), Int(0)])],
        for parameterized measurement.
        """
        # Notice the list is walked in reverse mode
        # This is because the AST measure node has a bit first operand and a qubit second operand
        expanded_args: list[list[Any]] = []

        for ast_arg in reversed(instruction.operands):
            if self._is_qubit_type(ast_arg):
                expanded_args.append(self._get_qubits(ast_arg))
            elif self._is_bit_type(ast_arg):
                expanded_args.append(self._get_bits(ast_arg))
            else:
                msg = f"argument {ast_arg!r} is neither of qubit nor bit type"
                raise TypeError(msg)

        parameters = self._MEASURE_ALIASES.get(instruction.name)
        if not parameters and instruction.parameters:
            parameters = [self._ast_literal_to_ir_literal(parameter) for parameter in instruction.parameters]
        if parameters:
            number_of_operands = len(expanded_args[0])
            expanded_args.append([parameters] * number_of_operands)
        return list(zip(*expanded_args, strict=False))

    @staticmethod
    def _create_analyzer() -> cqasm.Analyzer:
        without_defaults = False
        return cqasm.Analyzer("3.0", without_defaults)

    def _get_gate_generator(self, instruction: cqasm.semantic.GateInstruction) -> Callable[..., Gate]:
        gate_name = instruction.gate.name
        if gate_name in ["inv", "pow", "ctrl"]:
            modified_gate_generator = cast("Callable[..., SingleQubitGate]", self._get_gate_generator(instruction.gate))

            match gate_name:
                case "inv":
                    return InverseGateModifier(modified_gate_generator)

                case "pow":
                    gate = instruction.gate
                    exponent = gate.parameters[0].value
                    return PowerGateModifier(exponent, modified_gate_generator)

                case "ctrl":
                    return ControlGateModifier(modified_gate_generator)

                case _:
                    msg = "parsing error: unknown unitary instruction"
                    raise OSError(msg)
        return lambda *args: default_gate_set[gate_name](*args)

    def _get_non_gate_instruction_generator(
        self, instruction: cqasm.semantic.NonGateInstruction
    ) -> Callable[..., NonUnitary | ControlInstruction]:
        if instruction.name in self._MEASURE_ALIASES:
            return lambda *args: default_non_unitary_set["measure"](*args)
        if instruction.name in default_control_instruction_set:
            return lambda *args: default_control_instruction_set[instruction.name](*args)
        return lambda *args: default_non_unitary_set[instruction.name](*args)

    @staticmethod
    @overload
    def _get_registry(
        ast: Any,
        register_cls: type[QubitRegister],
        type_check: Callable[[Any], bool],
    ) -> QubitRegistry: ...

    @staticmethod
    @overload
    def _get_registry(
        ast: Any,
        register_cls: type[BitRegister],
        type_check: Callable[[Any], bool],
    ) -> BitRegistry: ...

    @staticmethod
    def _get_registry(
        ast: Any,
        register_cls: type[QubitRegister] | type[BitRegister],
        type_check: Callable[[Any], bool],
    ) -> Registry:
        if register_cls is QubitRegister:
            registry: QubitRegistry = OrderedDict()
            for variable in filter(type_check, ast.variables):
                registry[variable.name] = QubitRegister(variable.typ.size, variable.name)
            if not registry:
                registry[QubitRegister.default_name] = QubitRegister(0)
            return registry

        registry: BitRegistry = OrderedDict()
        for variable in filter(type_check, ast.variables):
            registry[variable.name] = BitRegister(variable.typ.size, variable.name)
        if not registry:
            registry[BitRegister.default_name] = BitRegister(0)
        return registry

    def _create_register_manager(self, ast: Any) -> RegisterManager:
        qubit_registry = self._get_registry(ast, QubitRegister, LibQasmParser._is_qubit_type)
        bit_registry = self._get_registry(ast, BitRegister, LibQasmParser._is_bit_type)
        return RegisterManager(qubit_registry, bit_registry)

    def circuit_from_string(self, s: str) -> Circuit:
        """Parse a cQASM string into a [Circuit][opensquirrel.Circuit] using the
        [libQASM](https://qutech-delft.github.io/libqasm/) parser.

        Args:
            s (str): The cQASM string to be parsed.

        Returns:
            The parsed circuit.

        """
        analyzer = LibQasmParser._create_analyzer()
        ast = cast("cqasm.semantic.Program | list[str]", analyzer.analyze_string(s))
        if not isinstance(ast, cqasm.semantic.Program):
            msg = "parsing error: " + ", ".join(ast)
            raise OSError(msg)

        if ast.block is None:
            msg = "AST does not have a Block"
            raise TypeError(msg)

        # Create RegisterManager
        self.register_manager = self._create_register_manager(ast)

        if not self.register_manager:
            msg = "parsing error: no registers found"
            raise OSError(msg)

        expanded_args: list[tuple[Any, ...]] = []
        # Parse statements
        for statement in filterfalse(LibQasmParser._is_comment, ast.block.statements):
            instruction_generator: Callable[..., Statement]
            if LibQasmParser._is_gate_instruction(statement):
                instruction_generator = self._get_gate_generator(statement)
                expanded_args = self._get_expanded_instruction_args(statement)
            elif LibQasmParser._is_non_gate_instruction(statement):
                instruction_generator = self._get_non_gate_instruction_generator(statement)
                expanded_args = (
                    self._get_expanded_measure_args(statement)
                    if statement.name == "measure" or statement.name in self._MEASURE_ALIASES
                    else self._get_expanded_instruction_args(statement)
                )
            elif LibQasmParser._is_asm_declaration(statement):
                asm_declaration = AsmDeclaration(statement.backend_name, statement.backend_code)
                self.ir.add_statement(asm_declaration)
            else:
                msg = "parsing error: unknown statement"
                raise OSError(msg)

            # For an SGMQ instruction:
            # expanded_args will contain a list with the list of qubits for each individual instruction,
            # while args will contain the list of qubits of an individual instruction
            if expanded_args:
                for args in expanded_args:
                    self.ir.add_statement(instruction_generator(*args))
                expanded_args = []
        return Circuit(self.register_manager, self.ir)
