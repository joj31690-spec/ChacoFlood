CXXFLAGS ?= -O2 -std=c++17 -Wall -Wextra -Wpedantic
CPPFLAGS += -Iinclude
MPICXX ?= mpic++

.PHONY: all check check-mpi simulators check-simulation
SIM_INPUTS = src/simulate.cpp include/runoff.hpp include/urban.hpp include/stormwater.hpp
SIM_DEFS = -DCHACO_SOURCE_REV='"$(shell sha256sum $(SIM_INPUTS) | sha256sum | cut -d' ' -f1)"' -DCHACO_BUILD_FLAGS='"$(CPPFLAGS) $(CXXFLAGS)"' -DCHACO_VARIANT_FLAGS='"$(VARIANT_FLAGS)"'
all: build/validate build/validate-omp

build:
	mkdir -p $@

build/validate: src/validate.cpp include/runoff.hpp | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $< -o $@

build/validate-omp: src/validate.cpp include/runoff.hpp | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -fopenmp $< -o $@

build/mpi-smoke: src/mpi_smoke.cpp | build
	$(MPICXX) $(CPPFLAGS) $(CXXFLAGS) -DOMPI_SKIP_MPICXX -fopenmp $< -o $@

check: all
	./build/validate > build/sequential.csv
	OMP_NUM_THREADS=2 ./build/validate-omp > build/openmp.csv
	cmp build/sequential.csv build/openmp.csv

check-mpi: build/mpi-smoke
	OMP_NUM_THREADS=1 mpirun -np 3 ./build/mpi-smoke

simulators: build/simulate build/simulate-omp build/simulate-mpi

build/simulate: $(SIM_INPUTS) Makefile | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(SIM_DEFS) $< -o $@

build/simulate-omp: VARIANT_FLAGS = -fopenmp
build/simulate-omp: $(SIM_INPUTS) Makefile | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(SIM_DEFS) $(VARIANT_FLAGS) $< -o $@

build/simulate-mpi: VARIANT_FLAGS = -DOMPI_SKIP_MPICXX -DCHACO_MPI -fopenmp
build/simulate-mpi: $(SIM_INPUTS) Makefile | build
	$(MPICXX) $(CPPFLAGS) $(CXXFLAGS) $(SIM_DEFS) $(VARIANT_FLAGS) $< -o $@

PYTHON ?= ../.venv/bin/python
check-simulation: simulators
	$(PYTHON) ../scripts/check_simulation.py
