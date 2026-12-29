# Writes the shared cases of tests/python/test_plain_tables.py with the R file, as run_cases() does with the Python one.
# Usage: Rscript --vanilla plain_tables_cases.R <tex_tables.R> <plain_tables.R> <cases.R>, from a project folder whose
# analysis/params.R reads the style's analysis/params.yml. cases.R makes `cases`, a list by case name of functions that
# return the table, and `overrides`, a list by case name of the settings that case overrides. The tables go to
# out/tables, their numbers to the folder the parameters name, and the refused cases' messages to out/errors.txt.
args <- commandArgs(trailingOnly = TRUE)
source("analysis/params.R")
source(args[[1]])
source(args[[2]])
source(args[[3]], encoding = "UTF-8")
errors <- character()
for (name in names(cases)) {
  message <- tryCatch(
    {
      style <- do.call(plain_table_style, c(list(param, param_path), overrides[[name]]))
      write_plain_table(cases[[name]](), file.path("out", "tables", paste0(name, ".tex")), style, made_by = "case.R")
      NULL
    },
    error = function(e) conditionMessage(e)
  )
  if (!is.null(message)) errors <- c(errors, paste0(name, "\t", message, "\n"))
}
dir.create("out", showWarnings = FALSE)
writeBin(charToRaw(enc2utf8(paste(errors, collapse = ""))), "out/errors.txt")
