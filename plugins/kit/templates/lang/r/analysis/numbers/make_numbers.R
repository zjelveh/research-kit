# Computes the paper's numbers that come from R and writes them to numbers.tex, which the paper reads. The path of
# numbers.tex is the parameter numbers_tex. Run it from the project root: Rscript analysis/numbers/make_numbers.R
# The authors can also run it with their project tool, research-kit: kit numbers_build.py --project .
source("analysis/numbers/numbers_emit.R") # emit_numbers() writes numbers.tex (a file from research-kit)
source("analysis/params.R") # param("name") reads a value or a path from analysis/params.yml

entries <- list(
  # list(name = "coverageMain", value = read.csv(param("sims_summary"))$coverage[1],
  #      format = "%.2f", src = param("sims_summary"))
)

emit_numbers(entries)
