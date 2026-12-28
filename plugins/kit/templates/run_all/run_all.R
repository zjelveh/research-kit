# research-kit: the run-all script (/kit:code, the run-all rules). It rebuilds everything the paper uses, in order:
# the input check first (when the project declares its inputs), then each step, then the numbers scripts, which
# write numbers.tex. Each runs as its own process from the project root, and the run stops at the first that fails.
# The project owns this file: a new driver goes into `steps`, in order. Attach the paper before the first run
# (scaffold.py attach-paper): the numbers scripts write into paper/, and attach-paper won't use a paper/ that exists.
# Run from the project root: Rscript analysis/run_all.R
if (!file.exists("analysis/run_all.R")) {
  stop("run_all: run this from the project root: Rscript analysis/run_all.R")
}
Sys.unsetenv(c("PYTHONPATH", "R_PROFILE_USER")) # So each R step starts in the project's renv, as numbers_build does.
# Runs one script, R, Python or shell, given as a path from the project root, in a process of its own. A failure stops
# the whole run.
run <- function(script) {
  cmd <- if (endsWith(script, ".py")) {
    c("uv", "run", "--locked", "python", script)
  } else if (endsWith(script, ".sh")) {
    c("bash", script)
  } else {
    c(file.path(R.home("bin"), "Rscript"), script)
  }
  message("run_all: ", script)
  status <- system2(cmd[[1]], shQuote(cmd[-1])) # system2 quotes the command itself
  if (status != 0) stop("run_all: ", script, " failed (exit ", status, ")", call. = FALSE)
}

if (file.exists("analysis/check_inputs.R")) {
  run("analysis/check_inputs.R")
}
steps <- c(
  # each driver, in order, as a path from the project root
)
for (step in steps) {
  run(step)
}
{{NUMBERS}}
