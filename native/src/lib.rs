//! Fixed-parameter scalar controllers for private desktop simulations only.
//! The Python side validates the formula and supplies register indices, never source code.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::sync::Arc;

mod thermal;

#[derive(Clone, Copy)]
enum Op {
    Neg,
    Add,
    Sub,
    Mul,
    Div,
    Pow,
    Abs,
    Min,
    Max,
    Clip,
    Integral,
    Derivative,
    Lowpass,
    Delay,
}

struct Instruction {
    op: Op,
    dst: usize,
    a: usize,
    b: usize,
    c: usize,
}

// Register 0..=4: error, setpoint, input, time, dt. Constants and parameters
// occupy identical slots in both banks. Only a successful step commits state.
#[pyclass(module = "_llm_pid_kernel")]
#[derive(Clone)]
struct FixedController {
    parameters: usize,
    program: Arc<[Instruction]>,
    previous: Vec<f64>,
    current: Vec<f64>,
    output: usize,
    first: bool,
}

type Encoded = (String, usize, usize, usize, usize);

#[pymethods]
impl FixedController {
    #[new]
    fn new(
        slots: Vec<f64>,
        code: Vec<Encoded>,
        output: usize,
        parameters: usize,
    ) -> PyResult<Self> {
        let n = slots.len();
        if n < 5
            || parameters > n - 5
            || output >= n
            || slots[4] <= 0.
            || !slots.iter().all(|v| v.is_finite())
        {
            return Err(PyValueError::new_err("Invalid controller registers"));
        }
        let mut program = Vec::with_capacity(code.len());
        for (name, dst, a, b, c) in code {
            if dst < 5 + parameters || dst >= n || a >= n || b >= n || c >= n {
                return Err(PyValueError::new_err("Invalid controller register index"));
            }
            let op = match name.as_str() {
                "neg" => Op::Neg,
                "add" => Op::Add,
                "sub" => Op::Sub,
                "mul" => Op::Mul,
                "div" => Op::Div,
                "pow" => Op::Pow,
                "abs" => Op::Abs,
                "min" => Op::Min,
                "max" => Op::Max,
                "clip" => Op::Clip,
                "integral" => Op::Integral,
                "derivative" => Op::Derivative,
                "lowpass" => Op::Lowpass,
                "delay" => Op::Delay,
                _ => return Err(PyValueError::new_err("Unknown controller operation")),
            };
            program.push(Instruction { op, dst, a, b, c });
        }
        Ok(Self {
            parameters,
            program: program.into(),
            previous: slots.clone(),
            current: slots,
            output,
            first: true,
        })
    }

    fn step(&mut self, setpoint: f64, input: f64, time: f64) -> PyResult<f64> {
        self.evaluate(setpoint, input, time)
            .map_err(PyValueError::new_err)
    }
}

impl FixedController {
    fn evaluate(&mut self, setpoint: f64, input: f64, time: f64) -> Result<f64, &'static str> {
        let signals = [setpoint - input, setpoint, input, time];
        if !signals.iter().all(|x| x.is_finite()) {
            return Err("Expected finite thermal signals");
        }
        let r = &mut self.current;
        let prev = &self.previous;
        r[..4].copy_from_slice(&signals);
        let dt = r[4];
        for &Instruction { op, dst, a, b, c } in self.program.iter() {
            let x = r[a];
            let value = match op {
                Op::Neg => -x,
                Op::Add => x + r[b],
                Op::Sub => x - r[b],
                Op::Mul => x * r[b],
                Op::Div => x / r[b],
                Op::Pow => {
                    if r[b].abs() > 16. {
                        return Err("Exponent exceeds runtime limit 16");
                    }
                    x.powf(r[b])
                }
                Op::Abs => x.abs(),
                Op::Min => {
                    if x <= r[b] {
                        x
                    } else {
                        r[b]
                    }
                }
                Op::Max => {
                    if x >= r[b] {
                        x
                    } else {
                        r[b]
                    }
                }
                Op::Clip => {
                    if r[b] > r[c] {
                        return Err("clip bounds reversed");
                    }
                    x.clamp(r[b], r[c])
                }
                Op::Integral => prev[dst] + x * dt,
                Op::Derivative => {
                    if self.first {
                        0.
                    } else {
                        (x - prev[a]) / dt
                    }
                }
                Op::Lowpass => {
                    if r[b] <= 0. {
                        return Err("lowpass time constant must be positive");
                    }
                    let last = if self.first { x } else { prev[dst] };
                    last + dt / (r[b] + dt) * (x - last)
                }
                Op::Delay => {
                    if self.first {
                        r[b]
                    } else {
                        prev[a]
                    }
                }
            };
            if !value.is_finite() {
                return Err("Non-finite controller result");
            }
            r[dst] = value;
        }
        self.first = false;
        std::mem::swap(&mut self.current, &mut self.previous);
        Ok(self.previous[self.output])
    }
}

#[pymodule]
fn _llm_pid_kernel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 2)?;
    m.add_class::<thermal::ThermalReplay>()?;
    m.add_class::<FixedController>()
}
