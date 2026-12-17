//! Disposable, fixed-setpoint replays. No Python objects, RNG or live state in workers.
use super::FixedController;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;
use rayon::{ThreadPool, ThreadPoolBuilder};
use std::sync::OnceLock;

// Keep desktop resource use bounded. A single preview never starts the pool.
fn workers() -> Option<&'static ThreadPool> {
    static POOL: OnceLock<Option<ThreadPool>> = OnceLock::new();
    POOL.get_or_init(|| {
        let count = std::thread::available_parallelism().ok()?.get().min(4);
        if count < 2 {
            return None;
        }
        ThreadPoolBuilder::new().num_threads(count).build().ok()
    })
    .as_ref()
}

type Sample = (f64, f64); // input, pwm
type Metrics = (f64, f64, Option<f64>, Option<f64>, f64);

// Match the host sum() used for lab integrals and PWM variation. CPython 3.12+
// compensates for rounding; the packaged 3.10 interpreter sums left-to-right.
#[derive(Default)]
struct Sum {
    total: f64,
    correction: f64,
}

impl Sum {
    fn add(&mut self, x: f64, compensate: bool) {
        let next = self.total + x;
        if compensate {
            self.correction += if self.total.abs() >= x.abs() {
                (self.total - next) + x
            } else {
                (x - next) + self.total
            };
        }
        self.total = next;
    }

    fn value(self) -> f64 {
        if self.correction.is_finite() {
            self.total + self.correction
        } else {
            self.total
        }
    }
}

#[pyclass(module = "_llm_pid_kernel", frozen)]
pub(super) struct ThermalReplay {
    target: f64,
    dt: f64,
    step_ms: f64,
    compensate: bool,
    initial: f64,
    ambient: f64,
    heater_coeff: f64,
    transfer: f64,
    cooling: f64,
    disturbance: Option<(usize, f64)>,
    noise: Vec<f64>,
    formula: Option<FixedController>,
}

#[pymethods]
impl ThermalReplay {
    #[new]
    fn new(
        target: f64,
        dt: f64,
        plant: [f64; 5],
        noise: Vec<f64>,
        disturbance: Option<(usize, f64)>,
        formula: Option<&FixedController>,
        compensate: bool,
    ) -> PyResult<Self> {
        let step_ms = (dt * 1000.).trunc();
        if !target.is_finite()
            || !step_ms.is_finite()
            || step_ms < 1.
            || !(1..=300).contains(&noise.len())
            || !plant.iter().chain(&noise).all(|x| x.is_finite())
            || disturbance.is_some_and(|(_, f)| !f.is_finite())
            || formula.is_some_and(|c| !c.first || c.current[4] != dt)
        {
            return Err(PyValueError::new_err("Invalid thermal replay inputs"));
        }
        let [initial, ambient, heater_coeff, transfer, cooling] = plant;
        Ok(Self {
            target,
            dt,
            step_ms,
            compensate,
            initial,
            ambient,
            heater_coeff,
            transfer,
            cooling,
            noise,
            disturbance,
            formula: formula.cloned(),
        })
    }

    fn trace(&self, py: Python<'_>, params: Vec<f64>) -> PyResult<Vec<Sample>> {
        py.detach(|| self.simulate(&params))
            .map_err(PyValueError::new_err)
    }

    // Keep input order, even for failed candidates. Only screening can discard an
    // arithmetic failure; a requested individual replay must surface the error.
    fn metrics(
        &self,
        py: Python<'_>,
        rows: Vec<Vec<f64>>,
        screen: bool,
    ) -> PyResult<Vec<Option<Metrics>>> {
        if rows.len() > 24 {
            return Err(PyValueError::new_err("Thermal candidate batch too large"));
        }
        let result = py.detach(|| {
            let evaluate = |params: &Vec<f64>| {
                self.simulate(params)
                    .map(|samples| self.summarize(&samples))
            };
            if rows.len() >= 4 {
                if let Some(pool) = workers() {
                    return pool.install(|| rows.par_iter().map(evaluate).collect::<Vec<_>>());
                }
            }
            rows.iter().map(evaluate).collect()
        });
        result
            .into_iter()
            .map(|outcome| match outcome {
                Ok(values) => Ok(Some(values)),
                Err(_) if screen => Ok(None),
                Err(reason) => Err(PyValueError::new_err(reason)),
            })
            .collect()
    }
}

impl ThermalReplay {
    fn seconds(&self, step: usize) -> f64 {
        (step as f64 * self.step_ms) / 1000.
    }

    fn simulate(&self, params: &[f64]) -> Result<Vec<Sample>, &'static str> {
        let count = self.formula.as_ref().map_or(3, |c| c.parameters);
        if params.len() != count || !params.iter().all(|x| x.is_finite()) {
            return Err("Invalid thermal controller parameters");
        }
        let mut controller = self.formula.clone();
        if let Some(c) = &mut controller {
            // Parameters follow the five input registers in both state banks.
            c.current[5..5 + count].copy_from_slice(params);
            c.previous[5..5 + count].copy_from_slice(params);
        }
        let mut temp = self.initial;
        let mut heater = self.initial;
        let mut cooling = self.cooling;
        let (mut integral, mut prev_error) = (0., 0.);
        let mut samples = Vec::with_capacity(self.noise.len() + 1);
        samples.push((temp, 0.));
        for (i, noise) in self.noise.iter().enumerate() {
            if let Some((at, factor)) = self.disturbance {
                if i == at {
                    cooling *= factor;
                }
            }
            let pwm = if let Some(c) = &mut controller {
                c.evaluate(self.target, temp, self.seconds(i))?
            } else {
                // HeatingSimulator.compute_pid: the first derivative is NOT zero.
                let error = self.target - temp;
                integral = (integral + error * self.dt).clamp(-500., 500.);
                let derivative = (error - prev_error) / self.dt;
                prev_error = error;
                let output = params[0] * error + params[1] * integral + params[2] * derivative;
                output.min(255.).max(0.)
            };
            // Preserve the reference operation order, including the separate noise addition.
            let target_heater = self.ambient + (pwm / 255.) * self.heater_coeff;
            heater += (target_heater - heater) * 0.1 * self.dt;
            let heat_in = (heater - temp) * self.transfer;
            let heat_out = (temp - self.ambient) * cooling;
            temp += (heat_in - heat_out) * self.dt;
            temp = (temp + noise).max(0.);
            samples.push((temp, pwm));
        }
        Ok(samples)
    }

    // Fixed-target subset of pid_lab.metrics. Use actual adjacent timestamps,
    // not a constant weight: their rounded differences affect candidate ties.
    fn summarize(&self, samples: &[Sample]) -> Metrics {
        let n = samples.len() - 1;
        let duration = self.seconds(n);
        let start = duration * 0.8;
        let amplitude = (self.target - self.initial).abs();
        let direction = (self.target - self.initial).signum();
        let [mut area, mut tail, mut variation] = [Sum::default(), Sum::default(), Sum::default()];
        let mut peak = 0_f64;
        let mut settled_from = 0;
        let mut left = amplitude;
        for i in 1..=n {
            let (input, pwm) = samples[i];
            let right = (self.target - input).abs();
            let (a, b) = (self.seconds(i - 1), self.seconds(i));
            let trapezoid = (b - a) * (left + right) / 2.;
            area.add(trapezoid, self.compensate);
            if a >= start {
                tail.add(trapezoid, self.compensate);
            } else if b > start {
                let cut = left + (start - a) / (b - a) * (right - left);
                tail.add((b - start) * (cut + right) / 2., self.compensate);
            }
            if left > amplitude * 0.02 {
                settled_from = i;
            }
            peak = peak.max(direction * (input - self.target));
            if i > 1 {
                variation.add((pwm - samples[i - 1].1).abs(), self.compensate);
            }
            left = right;
        }
        let overshoot = (amplitude > 0.).then(|| peak / amplitude * 100.);
        let settle = (amplitude > 0. && settled_from < n && left <= amplitude * 0.02)
            .then(|| self.seconds(settled_from));
        (
            area.value() / duration,
            tail.value() / (duration - start),
            overshoot,
            settle,
            variation.value(),
        )
    }
}
