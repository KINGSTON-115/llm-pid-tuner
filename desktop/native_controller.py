"""Optional acceleration for fixed-parameter, disposable thermal rollouts.

The existing ControllerFormula is the only parser and validator. Lower its
reachable assignments to scalar registers once per rollout, never on live I/O.
"""
import ast
import os

from core.controller_formula import ControllerFormula, finite
from sim.model import CONTROL_INTERVAL


def _load_kernel():
    if os.environ.get('LLM_PID_DISABLE_NATIVE') == '1':
        return None
    try:
        import _llm_pid_kernel as kernel
    except (ImportError, OSError):
        return None
    if getattr(kernel, 'API_VERSION', None) == 1:
        return getattr(kernel, 'FixedController', None)
    return None


_KERNEL = _load_kernel()
_BINARY = {ast.Add: 'add', ast.Sub: 'sub', ast.Mult: 'mul', ast.Div: 'div', ast.Pow: 'pow'}
_SUPPORTED = {'abs', 'min', 'max', 'clip', 'integral', 'derivative', 'lowpass', 'delay'}


class _Unsupported(Exception):
    """Use the reference interpreter for the entire rollout, not a partial step."""


def fixed_controller(formula: ControllerFormula, parameters: dict):
    if _KERNEL is None or type(formula) is not ControllerFormula or parameters.keys() != formula.parameters.keys():
        return None

    slots = [0., 0., 0., 0., CONTROL_INTERVAL]
    symbols = dict(error=0, setpoint=1, input=2, time=3, dt=4)
    code = []
    deferred = []

    def slot(value=0.):
        slots.append(finite(value))
        return len(slots) - 1

    def emit(op, a, b=0, c=0):
        dest = slot()
        code.append((op, dest, a, b, c))
        return dest

    def lower(node):
        if isinstance(node, ast.Name):
            return symbols[node.id]
        if isinstance(node, ast.Constant):
            return slot(node.value)
        if isinstance(node, ast.UnaryOp):
            arg = lower(node.operand)
            return emit('neg', arg) if isinstance(node.op, ast.USub) else arg
        if isinstance(node, ast.BinOp):
            return emit(_BINARY[type(node.op)], lower(node.left), lower(node.right))
        if not isinstance(node, ast.Call) or node.func.id not in _SUPPORTED:
            raise _Unsupported
        op = node.func.id
        if op == 'delay':
            # Complex initializers are lazy (evaluated on the first sample only).
            # Never hoist one into an instruction that would run at every step.
            if len(node.args) == 2 and not isinstance(node.args[1], (ast.Name, ast.Constant)):
                raise _Unsupported
            initial = lower(node.args[1]) if len(node.args) == 2 else slot()
            deferred.append((len(code), node.args[0]))
            return emit('delay', 0, initial)
        args = [lower(child) for child in node.args]
        if op in ('min', 'max'):
            result = args[0]
            for arg in args[1:]:
                result = emit(op, result, arg)
            return result
        return emit(op, *args)

    symbols.update((name, slot(value)) for name, value in parameters.items())
    try:
        for name in formula.order:
            value = lower(formula.expressions[name])
            if name == formula.output:
                low, high = formula.output_limits
                value = emit('clip', value, slot(low), slot(high))
            symbols[name] = value
        # Feedback reads the previous sample, including output saturation. Resolve
        # only after all assignments; lowering nested delays extends this queue.
        for index, expression in deferred:
            op, dest, _, initial, _ = code[index]
            code[index] = (op, dest, lower(expression), initial, 0)
    except _Unsupported:
        return None
    return _KERNEL(slots, code, symbols[formula.output])
