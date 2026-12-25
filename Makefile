OUTPUT ?= $(CURDIR)/build
IMAGE ?= fpu060:local

.PHONY: build dist test
build:
	docker build --target dist --output "$(OUTPUT)" .

dist:
	docker build --target dist -t $(IMAGE) .

test:
	docker build --target test -t fpu060:test .
	docker run --rm --network none -e PYTEST_XDIST_AUTO_NUM_WORKERS=2 -e OPENBLAS_NUM_THREADS=2 -e OMP_NUM_THREADS=2 -e MKL_NUM_THREADS=2 fpu060:test
