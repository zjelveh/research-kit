# research-kit: check the files the paper starts from against analysis/inputs.yml (declared inputs spec §4). Base R.
# Run it from the project root, before the pipeline: Rscript analysis/check_inputs.R (or source() it first in the
# run-all script). Each entry's path is its param's value in analysis/params.yml, read through analysis/params.R. It
# names every input that is missing, or whose size or SHA-256 differs from the version accepted, and stops (exit 1);
# with all matching it says so. SHA-256 comes from tools::sha256sum() (R 4.5 and later), else the system's sha256sum,
# shasum or (Windows) certutil; with none of them it stops, unless run with --sizes-only, which checks sizes alone.
local({
  here <- NULL                                   # this file: run by Rscript --file=, or source()d
  for (i in rev(seq_len(sys.nframe()))) {
    if (identical(sys.function(i), base::source)) {
      f <- sys.frame(i)
      if (is.character(f$ofile)) here <- normalizePath(if (isTRUE(f$chdir)) basename(f$ofile) else f$ofile,
                                                       mustWork = FALSE)
      break
    }
  }
  if (is.null(here)) {
    arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
    if (length(arg)) here <- normalizePath(sub("^--file=", "", arg[[1L]]), mustWork = FALSE)
  }
  analysis <- if (is.null(here)) file.path(getwd(), "analysis") else dirname(here)
  keys <- c("param", "made_by", "why", "access", "sha256", "bytes", "accepted")
  leave <- function(status, ...) {             # a script stops R; sourced in an interactive session, it stops the call
    if (interactive()) stop(..., call. = FALSE)
    message(...)
    quit(save = "no", status = status)
  }
  fail <- function(...) leave(2, "check_inputs: ERROR: ", ...)

  scalar <- function(t, where) {               # 'single-quoted', "double-quoted" (\" and \\), or plain
    t <- trimws(t)
    if (startsWith(t, "'")) {
      body <- substr(t, 2L, nchar(t) - 1L)
      if (nchar(t) < 2L || !endsWith(t, "'") || grepl("'", gsub("''", "", body, fixed = TRUE), fixed = TRUE)) {
        fail(where, ": unbalanced single quotes: ", t)
      }
      return(gsub("''", "'", body, fixed = TRUE))
    }
    if (startsWith(t, "\"")) {
      if (nchar(t) < 2L || !endsWith(t, "\"")) fail(where, ": unbalanced double quotes: ", t)
      body <- substr(t, 2L, nchar(t) - 1L)
      if (grepl("\\\\[^\"\\\\]|\\\\$", gsub("\\\\[\"\\\\]", "", body, perl = TRUE), perl = TRUE)) {
        fail(where, ": an escape other than \\\" or \\\\: ", t)
      }
      return(gsub("\\\\([\"\\\\])", "\\1", body, perl = TRUE))
    }
    sub("[ \t]#.*$", "", t)                      # a plain value ends where a comment starts, as in YAML
  }

  manifest <- file.path(analysis, "inputs.yml")  # literal: the manifest, beside this script
  shown <- "analysis/inputs.yml"                 # literal: the manifest, as messages name it
  if (!file.exists(manifest)) fail("no ", manifest)
  lines <- readLines(manifest, warn = FALSE, encoding = "UTF-8")
  entries <- list()
  for (n in seq_along(lines)) {
    line <- sub("[ \t]+$", "", lines[[n]])
    if (!nzchar(trimws(line)) || startsWith(trimws(line), "#")) next
    m <- regmatches(line, regexec("^(- |  )([a-z][a-z0-9_]*):(?: (.*))?$", line, perl = TRUE))[[1L]]
    where <- paste0(shown, ":", n)
    if (!length(m)) fail(where, ": not a manifest line: ", line)
    m <- setNames(as.list(m[-1L]), c("lead", "key", "value"))
    if (m$lead == "  " && !length(entries)) fail(where, ": not a manifest line: ", line)
    if (m$lead == "- ") entries[[length(entries) + 1L]] <- list(.line = n)
    key <- m$key
    e <- entries[[length(entries)]]
    if (!key %in% keys || !is.null(e[[key]])) fail(where, ": ", if (key %in% keys) "a second" else "an unknown", " key ", key)
    e[[key]] <- scalar(m$value, where)
    entries[[length(entries)]] <- e
  }
  seen <- character()
  for (e in entries) {
    where <- paste0(shown, ":", e$.line)
    missing <- setdiff(keys, names(e))
    if (length(missing)) fail(where, ": the entry lacks ", paste(missing, collapse = ", "))
    if (e$param %in% seen) fail(where, ": ", e$param, " is listed twice")
    seen <- c(seen, e$param)
    if (!grepl("^[0-9a-f]{64}$", e$sha256) || !grepl("^[0-9]+$", e$bytes) ||
        !grepl("^[0-9]{4}-[0-9]{2}-[0-9]{2}$", e$accepted)) {
      fail(where, ": ", e$param, " needs a 64-hex sha256, a whole bytes count and an accepted date (YYYY-MM-DD)")
    }
  }

  reader <- file.path(analysis, "params.R")      # literal: the kit's parameter reader
  if (!file.exists(reader)) fail("no ", reader)
  source(reader)                                 # source(), so the reader finds its own place
  how <- Sys.getenv("KIT_INPUTS_SHA256")         # tests choose among the ways; otherwise the first that works
  tools_sha <- if (how %in% c("", "tools")) get0("sha256sum", envir = asNamespace("tools"), mode = "function") else NULL
  tools_found <- Sys.which(c("sha256sum", "shasum", "certutil"))
  if (.Platform$OS.type != "windows") tools_found <- tools_found[c("sha256sum", "shasum")]
  system_sha <- if (how %in% c("", "system")) Filter(nzchar, tools_found) else character()
  sha256 <- if (!is.null(tools_sha)) {
    function(path) unname(tools_sha(path))
  } else if (length(system_sha)) {
    function(path) {
      tool <- names(system_sha)[[1L]]
      args <- switch(tool, shasum = c("-a", "256", shQuote(path)), certutil = c("-hashfile", shQuote(path), "SHA256"),
                     shQuote(path))
      out <- system2(system_sha[[1L]], args, stdout = TRUE)
      if (tool == "certutil") return(tolower(gsub(" ", "", out[[2L]], fixed = TRUE)))
      sub("^\\\\", "", strsplit(out[[1L]], " ", fixed = TRUE)[[1L]][[1L]])   # GNU marks an escaped name with \\
    }
  } else NULL
  sizes_only <- "--sizes-only" %in% commandArgs(trailingOnly = TRUE)
  if (is.null(sha256) && !sizes_only) {
    fail("no way to compute SHA-256 here (R before 4.5, and no sha256sum, shasum or certutil); install one, or ",
         "run with --sizes-only to compare sizes alone")
  }

  problems <- character()
  for (e in entries) {
    path <- tryCatch(param_path(e$param), error = function(err) NULL)
    if (is.null(path)) {
      problems <- c(problems, paste0(e$param, ": no path parameter of that name"))
    } else if (!file_test("-f", path)) {
      problems <- c(problems, paste0(e$param, ": missing (", path, ")"))
    } else if (file.size(path) != as.numeric(e$bytes)) {
      problems <- c(problems, paste0(e$param, ": ", format(file.size(path), scientific = FALSE), " bytes, but ",
                                     e$bytes, " were accepted on ", e$accepted, " (", path, ")"))
    } else if (!is.null(sha256) && sha256(path) != e$sha256) {
      problems <- c(problems, paste0(e$param, ": its contents differ from the version accepted on ", e$accepted,
                                     " (", path, ")"))
    }
  }
  if (is.null(sha256)) {
    message("check_inputs: warning: --sizes-only: only sizes were checked, not contents")
  }
  if (length(problems)) {
    leave(1, "check_inputs: these inputs don't match analysis/inputs.yml; obtain the accepted versions, or accept the ",
          "new ones (research-kit's inputs.py accept) with the user's agreement:\n  ", paste(problems, collapse = "\n  "))
  }
  cat(sprintf("inputs: %d match analysis/inputs.yml\n", length(entries)))
})
