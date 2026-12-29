# Counts for kit cleanup.py rerun: defines the mark in the copy's R files, .kit_ran(), for every R process a script
# starts (cleanup spec section 3.4). R reads this file through R_PROFILE, in place of the machine's own site profile,
# which it reads first. Each mark's number goes to KIT_RAN_LOG once in each process, as R, a tab and the number.
local({
  own <- Sys.getenv("KIT_R_PROFILE")
  if (nzchar(own) && file.exists(own)) {
    sys.source(own, baseenv())
  }
  log <- Sys.getenv("KIT_RAN_LOG")
  seen <- logical()
  mark <- function(n) {
    if (!isTRUE(seen[n])) {
      seen[n] <<- TRUE
      cat(sprintf("R\t%d\n", n), file = log, append = TRUE)
    }
    invisible()
  }
  attach(list(.kit_ran = mark), name = "kit_ran", warn.conflicts = FALSE)
})
