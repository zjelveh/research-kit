# research-kit: check the files the paper starts from against analysis/inputs.yml (declared inputs spec §4). Base R.
# Run it from the project root, before the pipeline: Rscript analysis/check_inputs.R (or source() it first in the
# run-all script). Each entry's path is its param's value in analysis/params.yml, read through analysis/params.R. It
# names every input that is missing, or whose size or SHA-256 differs from the version accepted, and stops (exit 1);
# with all matching it says so. SHA-256 comes from tools::sha256sum() (R 4.5 and later), else the system's sha256sum,
# shasum or (Windows) certutil; with none of them it stops, unless run with --sizes-only, which checks sizes alone.
# A folder entry (one with files:) is checked file by file against analysis/inputs/<param>.sha256 (folder inputs spec).
# research-kit check_inputs: folder entries
local({
  here <- NULL # this file: run by Rscript --file=, or source()d
  for (i in rev(seq_len(sys.nframe()))) {
    if (identical(sys.function(i), base::source)) {
      f <- sys.frame(i)
      if (is.character(f$ofile)) {
        here <- normalizePath(if (isTRUE(f$chdir)) basename(f$ofile) else f$ofile, mustWork = FALSE)
      }
      break
    }
  }
  if (is.null(here)) {
    arg <- grep("^--file=", commandArgs(FALSE), value = TRUE)
    if (length(arg)) here <- normalizePath(sub("^--file=", "", arg[[1L]]), mustWork = FALSE)
  }
  analysis <- if (is.null(here)) file.path(getwd(), "analysis") else dirname(here)
  keys <- c("param", "made_by", "why", "access", "sha256", "bytes", "accepted")
  optional <- "files" # a folder entry's patterns
  # A script ends R with the status. Sourced in an interactive session, only the call stops.
  leave <- function(status, ...) {
    if (interactive()) {
      stop(..., call. = FALSE)
    }
    message(...)
    quit(save = "no", status = status)
  }
  fail <- function(...) leave(2, "check_inputs: ERROR: ", ...)

  # A YAML scalar is 'single-quoted', "double-quoted" (with \" and \\), or plain.
  scalar <- function(t, where) {
    t <- trimws(t)
    if (startsWith(t, "'")) {
      body <- substr(t, 2L, nchar(t) - 1L)
      if (nchar(t) < 2L || !endsWith(t, "'") || grepl("'", gsub("''", "", body, fixed = TRUE), fixed = TRUE)) {
        fail(where, ": unbalanced single quotes: ", t)
      }
      return(gsub("''", "'", body, fixed = TRUE))
    }
    if (startsWith(t, "\"")) {
      if (nchar(t) < 2L || !endsWith(t, "\"")) {
        fail(where, ": unbalanced double quotes: ", t)
      }
      body <- substr(t, 2L, nchar(t) - 1L)
      if (grepl("\\\\[^\"\\\\]|\\\\$", gsub("\\\\[\"\\\\]", "", body, perl = TRUE), perl = TRUE)) {
        fail(where, ": an escape other than \\\" or \\\\: ", t)
      }
      return(gsub("\\\\([\"\\\\])", "\\1", body, perl = TRUE))
    }
    sub("[ \t]#.*$", "", t) # a plain value ends where a comment starts, as in YAML
  }

  # Folder entries (folder inputs spec §1): the patterns, the walk and the match, as check_inputs.py has them.
  split_patterns <- function(text) trimws(strsplit(text, " | ", fixed = TRUE)[[1L]])
  pattern_problem <- function(text) {
    for (pat in split_patterns(text)) {
      segs <- strsplit(pat, "/", fixed = TRUE)[[1L]]
      if (!nzchar(pat) || startsWith(pat, "/") || endsWith(pat, "/") || any(!nzchar(segs))) {
        return(paste0("pattern '", pat, "': a path inside the folder, with no leading or doubled /"))
      }
      if (any(segs %in% c(".", ".."))) {
        return(paste0("pattern '", pat, "': no . or .. segments"))
      }
      if (any(grepl("**", segs, fixed = TRUE) & segs != "**") || segs[[length(segs)]] == "**") {
        return(paste0("pattern '", pat, "': ** only as a whole segment followed by /"))
      }
    }
    NULL
  }
  special <- c(".", "\\", "|", "(", ")", "[", "]", "{", "}", "^", "$", "*", "+", "?", "/", "-") # regex characters
  segment_regex <- function(seg) {
    if (seg == "**") {
      return("(?:[^/.][^/]*/)*")
    } # literal: any folders, none hidden
    chars <- strsplit(seg, "", fixed = TRUE)[[1L]]
    body <- vapply(
      chars,
      function(ch) {
        if (ch == "*") {
          "[^/]*"
        } else if (ch == "?") {
          "[^/]"
        } else if (ch %in% special) {
          paste0("\\", ch)
        } else {
          ch
        } # literal: regex
      },
      ""
    )
    paste0(if (startsWith(seg, ".")) "" else "(?!\\.)", paste(body, collapse = ""))
  }
  pattern_regex <- function(pat) {
    segs <- strsplit(pat, "/", fixed = TRUE)[[1L]]
    out <- ""
    for (i in seq_along(segs)) {
      out <- paste0(out, segment_regex(segs[[i]]), if (segs[[i]] == "**" || i == length(segs)) "" else "/")
    }
    paste0("^", out, "$")
  }
  # The walk never enters a symlinked folder, and lists a dangling link apart.
  walk <- function(folder) {
    files <- character()
    dangling <- character()
    go <- function(d, prefix) {
      names <- list.files(d, all.files = TRUE, no.. = TRUE)
      if (!length(names)) {
        return(invisible())
      }
      p <- file.path(d, names)
      rel <- paste0(prefix, names)
      link <- nzchar(Sys.readlink(p))
      dangling <<- c(dangling, rel[link & !file.exists(p)])
      files <<- c(files, rel[file_test("-f", p)]) # regular files, and links to them
      for (i in which(dir.exists(p) & !link)) {
        go(p[[i]], paste0(rel[[i]], "/"))
      }
    }
    go(folder, "")
    if (length(files) && .Platform$OS.type != "windows" && nzchar(Sys.which("find"))) {
      # file_test("-f") takes any file that isn't a folder; leave out FIFOs, sockets and devices, as Python does
      special <- suppressWarnings(system2(
        "find",
        c(
          "-L",
          shQuote(folder),
          shQuote("("),
          "-type",
          "p",
          "-o",
          "-type",
          "s",
          "-o",
          "-type",
          "b",
          "-o",
          "-type",
          "c",
          shQuote(")"),
          "-print"
        ),
        stdout = TRUE,
        stderr = FALSE
      ))
      start <- paste0(sub("/+$", "", folder), "/")
      files <- setdiff(files, substring(special[startsWith(special, start)], nchar(start) + 1L))
    }
    list(files = sort(files, method = "radix"), dangling = sort(dangling, method = "radix"))
  }
  # Names are marked as UTF-8 for matching, so ? is one character in any locale.
  as_utf8 <- function(x) {
    ok <- validUTF8(x)
    Encoding(x[ok]) <- "UTF-8"
    list(x = x, ok = ok)
  }
  matching <- function(folder, text) {
    rx <- vapply(split_patterns(text), pattern_regex, "")
    hit <- function(rel) {
      if (!length(rel)) {
        return(logical())
      }
      u <- as_utf8(rel)
      out <- logical(length(rel))
      for (x in rx) {
        out[u$ok] <- out[u$ok] | grepl(x, u$x[u$ok], perl = TRUE)
        out[!u$ok] <- out[!u$ok] | grepl(x, rel[!u$ok], perl = TRUE, useBytes = TRUE)
      }
      out
    }
    w <- walk(folder)
    list(files = w$files[hit(w$files)], dangling = w$dangling[hit(w$dangling)])
  }
  # A name's bytes, so the listing's names (UTF-8) and the walk's (native) compare.
  bytes_key <- function(x) {
    vapply(x, function(s) paste(as.character(charToRaw(s)), collapse = ""), "", USE.NAMES = FALSE)
  }

  manifest <- file.path(analysis, "inputs.yml") # literal: the manifest, beside this script
  shown <- "analysis/inputs.yml" # literal: the manifest, as messages name it
  if (!file.exists(manifest)) {
    fail("no ", manifest)
  }
  lines <- readLines(manifest, warn = FALSE, encoding = "UTF-8")
  entries <- list()
  for (n in seq_along(lines)) {
    line <- sub("[ \t]+$", "", lines[[n]])
    if (!nzchar(trimws(line)) || startsWith(trimws(line), "#")) {
      next
    }
    m <- regmatches(line, regexec("^(- |  )([a-z][a-z0-9_]*):(?: (.*))?$", line, perl = TRUE))[[1L]]
    where <- paste0(shown, ":", n)
    if (!length(m)) {
      fail(where, ": not a manifest line: ", line)
    }
    m <- setNames(as.list(m[-1L]), c("lead", "key", "value"))
    if (m$lead == "  " && !length(entries)) {
      fail(where, ": not a manifest line: ", line)
    }
    if (m$lead == "- ") {
      entries[[length(entries) + 1L]] <- list(.line = n)
    }
    key <- m$key
    e <- entries[[length(entries)]]
    known <- c(keys, optional)
    if (!key %in% known || !is.null(e[[key]])) {
      fail(where, ": ", if (key %in% known) "a second" else "an unknown", " key ", key)
    }
    e[[key]] <- scalar(m$value, where)
    entries[[length(entries)]] <- e
  }
  seen <- character()
  for (e in entries) {
    where <- paste0(shown, ":", e$.line)
    missing <- setdiff(keys, names(e))
    if (length(missing)) {
      fail(where, ": the entry lacks ", paste(missing, collapse = ", "))
    }
    if (e$param %in% seen) {
      fail(where, ": ", e$param, " is listed twice")
    }
    seen <- c(seen, e$param)
    if (
      !grepl("^[0-9a-f]{64}$", e$sha256) ||
        !grepl("^[0-9]+$", e$bytes) ||
        !grepl("^[0-9]{4}-[0-9]{2}-[0-9]{2}$", e$accepted)
    ) {
      fail(where, ": ", e$param, " needs a 64-hex sha256, a whole bytes count and an accepted date (YYYY-MM-DD)")
    }
    if (!is.null(e$files)) {
      bad <- pattern_problem(e$files)
      if (!is.null(bad)) fail(where, ": ", e$param, ": ", bad)
    }
  }

  reader <- file.path(analysis, "params.R") # literal: the kit's parameter reader
  if (!file.exists(reader)) {
    fail("no ", reader)
  }
  source(reader) # source(), so the reader finds its own place
  how <- Sys.getenv("KIT_INPUTS_SHA256") # tests choose among the ways; otherwise the first that works
  tools_sha <- if (how %in% c("", "tools")) get0("sha256sum", envir = asNamespace("tools"), mode = "function") else NULL
  tools_found <- Sys.which(c("sha256sum", "shasum", "certutil"))
  if (.Platform$OS.type != "windows") {
    tools_found <- tools_found[c("sha256sum", "shasum")]
  }
  system_sha <- if (how %in% c("", "system")) Filter(nzchar, tools_found) else character()
  sha256 <- if (!is.null(tools_sha)) {
    function(path) unname(tools_sha(path))
  } else if (length(system_sha)) {
    function(path) {
      ascii <- 127L # literal: the largest ASCII code
      if (any(as.integer(charToRaw(path)) > ascii)) {
        # A name the locale can't pass to a command, as in a C locale, is hashed through an ASCII-named link to it.
        link <- tempfile(fileext = ".input")
        from <- if (startsWith(path, "/")) path else file.path(getwd(), path)
        if (!isTRUE(suppressWarnings(file.symlink(from, link)))) {
          file.copy(path, link)
        }
        on.exit(unlink(link))
        path <- link
      }
      tool <- names(system_sha)[[1L]]
      args <- switch(
        tool,
        shasum = c("-a", "256", shQuote(path)),
        certutil = c("-hashfile", shQuote(path), "SHA256"),
        shQuote(path)
      )
      out <- system2(system_sha[[1L]], args, stdout = TRUE)
      if (tool == "certutil") {
        return(tolower(gsub(" ", "", out[[2L]], fixed = TRUE)))
      }
      sub("^\\\\", "", strsplit(out[[1L]], " ", fixed = TRUE)[[1L]][[1L]]) # GNU marks an escaped name with \\
    }
  } else {
    NULL
  }
  sizes_only <- "--sizes-only" %in% commandArgs(trailingOnly = TRUE)
  if (is.null(sha256) && !sizes_only) {
    fail(
      "no way to compute SHA-256 here (R before 4.5, and no sha256sum, shasum or certutil); install one, or ",
      "run with --sizes-only to compare sizes alone"
    )
  }

  # A listing's SHA-256 with CRLF and CR made LF, as check_inputs.py takes it.
  listing_sha <- function(listing) {
    bytes <- readBin(listing, "raw", file.size(listing))
    text <- gsub("\r", "\n", gsub("\r\n", "\n", rawToChar(bytes), fixed = TRUE), fixed = TRUE)
    tmp <- tempfile(fileext = ".sha256")
    on.exit(unlink(tmp))
    writeBin(charToRaw(text), tmp)
    sha256(tmp)
  }
  folder_problems <- function(e, folder) {
    if (!dir.exists(folder)) {
      return(paste0(e$param, ": missing (", folder, ")"))
    }
    shown_listing <- paste0("analysis/inputs/", e$param, ".sha256") # literal: the listing, as messages name it
    listing <- file.path(analysis, "inputs", paste0(e$param, ".sha256"))
    if (!file.exists(listing)) {
      return(paste0(e$param, ": its listing ", shown_listing, " is missing"))
    }
    if (!is.null(sha256) && listing_sha(listing) != e$sha256) {
      return(paste0(e$param, ": its listing ", shown_listing, " isn't the one accepted on ", e$accepted))
    }
    rows <- readLines(listing, warn = FALSE, encoding = "UTF-8")
    rows <- rows[nzchar(rows)]
    m <- regmatches(rows, regexec("^([0-9a-f]{64})  (.*)$", rows, perl = TRUE))
    if (any(lengths(m) == 0L)) {
      return(paste0(e$param, ": ", shown_listing, " has a line that isn't <sha256>  <path>"))
    }
    listed <- setNames(vapply(m, `[[`, "", 2L), vapply(m, `[[`, "", 3L)) # literal: the match's groups
    now <- matching(folder, e$files)$files
    lk <- bytes_key(names(listed))
    nk <- bytes_key(now)
    out <- character()
    for (rel in names(listed)[!lk %in% nk]) {
      out <- c(out, paste0(e$param, ": ", rel, " missing (", folder, ")"))
    }
    for (rel in now[!nk %in% lk]) {
      out <- c(
        out,
        paste0(
          e$param,
          ": ",
          rel,
          " is new: it matches '",
          e$files,
          "' but isn't in ",
          shown_listing,
          " (",
          folder,
          ")"
        )
      )
    }
    if (!is.null(sha256)) {
      for (i in which(nk %in% lk)) {
        rel <- now[[i]]
        if (sha256(file.path(folder, rel)) != listed[[match(nk[[i]], lk)]]) {
          out <- c(
            out,
            paste0(
              e$param,
              ": ",
              rel,
              ": its contents differ from the version accepted on ",
              e$accepted,
              " (",
              folder,
              ")"
            )
          )
        }
      }
    } else if (!length(out)) {
      total <- sum(file.size(file.path(folder, now)))
      if (total != as.numeric(e$bytes)) {
        out <- c(
          out,
          paste0(
            e$param,
            ": its files total ",
            format(total, scientific = FALSE),
            " bytes, but ",
            e$bytes,
            " were accepted on ",
            e$accepted,
            " (",
            folder,
            ")"
          )
        )
      }
    }
    out
  }

  problems <- character()
  for (e in entries) {
    path <- tryCatch(param_path(e$param), error = function(err) NULL)
    if (is.null(path)) {
      problems <- c(problems, paste0(e$param, ": no path parameter of that name"))
    } else if (!is.null(e$files)) {
      problems <- c(problems, folder_problems(e, path))
    } else if (!file_test("-f", path)) {
      problems <- c(problems, paste0(e$param, ": missing (", path, ")"))
    } else if (file.size(path) != as.numeric(e$bytes)) {
      problems <- c(
        problems,
        paste0(
          e$param,
          ": ",
          format(file.size(path), scientific = FALSE),
          " bytes, but ",
          e$bytes,
          " were accepted on ",
          e$accepted,
          " (",
          path,
          ")"
        )
      )
    } else if (!is.null(sha256) && sha256(path) != e$sha256) {
      problems <- c(
        problems,
        paste0(e$param, ": its contents differ from the version accepted on ", e$accepted, " (", path, ")")
      )
    }
  }
  if (is.null(sha256)) {
    message(
      "check_inputs: warning: --sizes-only: only sizes were checked, not contents",
      if (any(vapply(entries, function(e) !is.null(e$files), TRUE))) " (nor the folder listings' own hashes)"
    )
  }
  if (length(problems)) {
    leave(
      1,
      "check_inputs: these inputs don't match analysis/inputs.yml; obtain the accepted versions, or accept the ",
      "new ones (research-kit's inputs.py accept) with the user's agreement:\n  ",
      paste(problems, collapse = "\n  ")
    )
  }
  cat(sprintf("inputs: %d match analysis/inputs.yml\n", length(entries)))
})
