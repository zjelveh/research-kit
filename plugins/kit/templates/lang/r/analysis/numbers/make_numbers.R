# Computes the paper's numbers that come from R. Run on its own from the project root
# (Rscript analysis/numbers/make_numbers.R), it writes them to the paper's numbers.tex (the numbers_tex parameter);
# the kit's numbers_build.py also runs it and keeps the claims ledger (research-kit languages spec §5).
# With the kit: kit numbers_build.py --project .
source("analysis/numbers/numbers_emit.R")  # the project's copy of the kit's emitter (research-kit)
source("analysis/params.R")  # param("name") reads analysis/params.yml (/kit:code): paths are never typed here

entries <- list(
  # list(name = "coverageMain", value = read.csv(param("sims_summary"))$coverage[1],
  #      format = "%.2f", src = param("sims_summary"))
)

emit_numbers(entries)
