# fpu060

Clean-room FPU emulation for 68LC060 Amigas, from the Motorola manuals, the published interfaces and black-box behaviour. It contains no vendor code.

| File | Replaces | Notes |
|---|---|---|
| `FastFPU` | The SoftIEEE exception handler and `softieee.library` | [FastFPU](docs/fastfpu.md) |
| `FastFPU-rounding` | The same | Rounds integer stores by the FPCR mode |
| `softieee.library` | The arithmetic library only | [Fast SoftIEEE library](docs/softieee.md) |

```sh
make build
make test
```

`make build` needs Docker and writes the files to `build/`. Set `OUTPUT` for another directory. `make dist` tags the same files as the image `fpu060:local` for other Docker builds.

Pushing a `v*` tag publishes the three files as a [release](https://github.com/anarkiwi/fpu060/releases).
