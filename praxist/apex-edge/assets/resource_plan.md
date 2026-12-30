# Resource plan

- Evaluator: pure Python standard library, 2 instruments x 3 horizons x 5 folds.
- Measured wall time for one complete evaluation: about 1-3 seconds on the device CPU.
- No GPU, no network, no package installs.
- Profiles: `cpu_eval` (cpu, pressure domains cpu + memory), up to 2 concurrent.
