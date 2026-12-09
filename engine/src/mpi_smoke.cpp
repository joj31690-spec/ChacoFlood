#include <mpi.h>
#include <omp.h>
#include <iostream>
#include <vector>

// Uneven rows, initial scatter, halo exchange, all ranks compute, final gather.
// This is a transport probe, not the distributed runoff solver.
int main(int argc, char** argv) {
    int support;
    MPI_Init_thread(&argc, &argv, MPI_THREAD_FUNNELED, &support);
    if (support < MPI_THREAD_FUNNELED) MPI_Abort(MPI_COMM_WORLD, 1);
    int rank, size, length;
    char host[MPI_MAX_PROCESSOR_NAME];
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    MPI_Comm_size(MPI_COMM_WORLD, &size);
    MPI_Get_processor_name(host, &length);
    const int rows=2*size+1, cols=4;
    std::vector<int> counts(size), offsets(size), input, output;
    if (rank==0) { input.resize(rows*cols); output.resize(rows*cols); }
    for (int r=0, start=0; r<size; ++r) {
        counts[r]=(rows/size+(r<rows%size))*cols;
        offsets[r]=start; start+=counts[r];
    }
    if (rank==0) for (int i=0; i<rows*cols; ++i) input[i]=i+1;
    const int count=counts[rank];
    std::vector<int> local(count+2*cols), computed(count);
    MPI_Scatterv(input.data(), counts.data(), offsets.data(), MPI_INT, local.data()+cols,
                 count, MPI_INT, 0, MPI_COMM_WORLD);
    const int before=rank>0?rank-1:MPI_PROC_NULL, after=rank+1<size?rank+1:MPI_PROC_NULL;
    MPI_Sendrecv(local.data()+cols,cols,MPI_INT,before,0,local.data()+count+cols,cols,MPI_INT,after,0,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
    MPI_Sendrecv(local.data()+count,cols,MPI_INT,after,1,local.data(),cols,MPI_INT,before,1,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
    int threads=0;
#pragma omp parallel reduction(+:threads)
    {
        ++threads;
#pragma omp for schedule(static)
        for (int i=0; i<count; ++i) computed[i]=local[i]+local[i+cols]+local[i+2*cols];
    }
    std::cout << "rank=" << rank << " host=" << host << " rows=" << count/cols << " threads=" << threads << std::endl;
    MPI_Gatherv(computed.data(),count,MPI_INT,output.data(),counts.data(),offsets.data(),MPI_INT,0,MPI_COMM_WORLD);
    int ok=1;
    if (rank==0) for (int i=0; i<rows*cols; ++i)
        if (output[i] != input[i]+(i>=cols?input[i-cols]:0)+(i+cols<rows*cols?input[i+cols]:0)) ok=0;
    MPI_Bcast(&ok,1,MPI_INT,0,MPI_COMM_WORLD);
    MPI_Finalize();
    return ok?0:1;
}
