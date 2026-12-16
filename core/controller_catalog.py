"""Built-in, editable scalar controllers for the Python heating plant only."""
from copy import deepcopy


def _param(value, low, high, step, locked=False):
    return dict(value=value, min=low, max=high, max_step=step, locked=locked)


_PID = dict(Kp=_param(1., 0., 15., 1.), Ki=_param(.1, 0., 2., .08), Kd=_param(.05, 0., 5., .1))
_SUM = 'acc = clip(delay(acc) + error * dt, -500, 500)\n'
_D = '(error - delay(error)) / dt'
# The first controller reproduces HeatingSimulator, including its first difference.
_TEMPLATES = {
    'classic': (_SUM + 'u = Kp * error + Ki * acc + Kd * ' + _D, _PID),
    'incremental': ('''de = error - delay(error)
u = delay(u) + Kp * de + Ki * dt * error + Kd * (de - delay(de)) / dt''', _PID),
    'backcalc': ('''acc = delay(acc) + dt * (Ki * error + Kaw * (delay(u) - delay(raw)))
raw = Kp * error + acc + Kd * derivative(error)
u = raw''', {**_PID, 'Kaw': _param(.5, .01, 3., .2)}),
    'filtered': (_SUM + 'u = Kp * error + Ki * acc - Kd * lowpass(derivative(input), tau)',
                 {**_PID, 'tau': _param(.4, .01, 5., .2)}),
    'feedforward': (_SUM + 'u = Kff * (setpoint - 20) + Kp * error + Ki * acc - Kd * derivative(input)',
                    {**_PID, 'Kff': _param(.7, 0., 1.5, .15)}),
    # Discrete current observer: predict from the previous saturated command,
    # then correct both states from this sample. Backward-Euler pole mapping.
    'ladrc': ('''wo = ratio * wc
pole = 1 / (1 + wo * dt)
prior = delay(z1, input) + dt * (delay(z2) + b0 * delay(u))
innovation = input - prior
z1 = prior + (1 - pole * pole) * innovation
z2 = delay(z2) + (1 - pole) ** 2 / dt * innovation
u = (wc * (setpoint - z1) - z2) / b0''',
              dict(wc=_param(.12, .04, .4, .05), ratio=_param(4., 2., 8., 1.),
                   b0=_param(.10, .04, .25, .02, locked=True))),
}
TEMPLATE_IDS = tuple(_TEMPLATES)


def template(name):
    equations, parameters = _TEMPLATES[name]
    return dict(equations=equations, parameters=deepcopy(parameters), output='u', output_limits=[0., 255.])
