# research-kit: reads R code for cleanup.py (cleanup spec section 3). Base R only.
#   Rscript --vanilla cleanup_code.R same <table>          compare pairs of files, layout and comments aside
#   Rscript --vanilla cleanup_code.R statements <table> <n>    list each file's statements, and write its marked copy;
#                                                          the marks' numbers start after n
# <table> is tab-separated, one line per job, without a header: for `same`, the old file and the new one; for
# `statements`, the file and where its marked copy goes ("" for none). The results go to standard output, one
# tab-separated line each, with tabs, line ends and backslashes in a text escaped.

# Calls that run the braces they are given as they are written, so a statement inside them can be marked.
RUNS_BRACES <- c(
  "local",
  "try",
  "tryCatch",
  "withCallingHandlers",
  "suppressWarnings",
  "suppressMessages",
  "suppressPackageStartupMessages",
  "with",
  "system.time",
  "on.exit",
  "invisible"
)
# Operators that do the same with the braces on their right.
RUNS_RIGHT <- c("%do%", "%dopar%", "%dorng%")
# Operators that give what is on their left to the call on their right, as its first argument.
PIPES <- c("%>%", "%<>%", "%T>%", "%$%")
# Calls that use an argument's code as text or as a formula: nothing inside them is marked.
QUOTES <- c(
  "quote",
  "bquote",
  "substitute",
  "expression",
  "expr",
  "exprs",
  "quo",
  "quos",
  "aes",
  "vars",
  "deparse",
  "body",
  "match.arg"
)
MARK <- ".kit_ran"

escaped <- function(x) {
  x <- gsub("\\", "\\\\", x, fixed = TRUE)
  x <- gsub("\t", "\\t", x, fixed = TRUE)
  x <- gsub("\r", "\\r", x, fixed = TRUE)
  gsub("\n", "\\n", x, fixed = TRUE)
}

emit <- function(...) cat(paste(escaped(c(...)), collapse = "\t"), "\n", sep = "")

use_utf8 <- function() {
  for (name in c("C.UTF-8", "en_US.UTF-8", "UTF-8")) {
    if (isTRUE(l10n_info()[["UTF-8"]])) {
      return(invisible())
    }
    suppressWarnings(Sys.setlocale("LC_CTYPE", name))
  }
}

# ---- the same code ----

is_brace <- function(e) is.call(e) && identical(e[[1L]], as.name("{"))

# The one statement inside braces, or the expression as it is.
unbraced <- function(e) {
  while (is_brace(e) && length(e) == 2L) {
    e <- e[[2L]]
  }
  e
}

# Where a call's body or branches are, for the calls whose braces the formatter adds.
bodies_of <- function(e) {
  if (!is.name(e[[1L]])) {
    return(integer())
  }
  at <- switch(as.character(e[[1L]]), "if" = c(3L, 4L), "for" = 4L, "while" = 3L, "repeat" = 2L, "function" = 3L)
  at[at <= length(e)]
}

# The code as nested lists, with what the formatter may change set aside: braces around the one statement of a branch,
# a loop or a function, and `=` for `<-`. An empty argument stays the empty name it is.
plain <- function(e) {
  if (is.expression(e) || is.pairlist(e)) {
    return(list("list", names(e), lapply(as.list(e), plain_part)))
  }
  if (!is.call(e)) {
    return(e)
  }
  for (i in bodies_of(e)) {
    e[i] <- list(unbraced(e[[i]]))
  }
  if (identical(e[[1L]], as.name("="))) {
    e[[1L]] <- as.name("<-")
  }
  list("call", names(e), lapply(as.list(e), plain_part))
}

plain_part <- function(x) if (is.call(x) || is.pairlist(x) || is.expression(x)) plain(x) else x

# A file's parsed code, or the parser's message as a character string.
code_of <- function(path) {
  tryCatch(parse(path, keep.source = FALSE, encoding = "UTF-8"), error = function(e) conditionMessage(e))
}

compare <- function(old, new) {
  a <- code_of(old)
  b <- code_of(new)
  if (is.character(a) || is.character(b)) {
    side <- if (is.character(a)) "old" else "new"
    return(c("unreadable", side, "", if (is.character(a)) a else b, ""))
  }
  if (identical(plain(a), plain(b))) {
    return(c("same", "", "", "", ""))
  }
  x <- statements(old)$tokens
  y <- statements(new)$tokens
  n <- min(nrow(x), nrow(y))
  at <- c(which(x$text[seq_len(n)] != y$text[seq_len(n)]), n + 1L)[1L]
  line <- function(t) if (at <= nrow(t)) t$line[at] else if (nrow(t)) t$line[nrow(t)] else 1L
  show <- function(path, t) trimws(readLines(path, warn = FALSE, encoding = "UTF-8")[line(t)])
  c("differs", line(x), line(y), show(old, x), show(new, y))
}

# ---- statements and marks ----

# A file's parse data, with each long string's whole text.
parse_data <- function(lines) {
  d <- utils::getParseData(parse(text = lines, keep.source = TRUE, encoding = "UTF-8"))
  if (is.null(d) || !nrow(d)) {
    return(NULL)
  }
  d <- d[d$token != "COMMENT", ]
  long <- d$terminal & grepl("^\\[[0-9]+ chars quoted with", d$text)
  d$text[long] <- vapply(which(long), function(i) string_between(lines, d[i, ]), "")
  d
}

string_between <- function(lines, at) {
  from <- place(lines[at$line1], at$col1)
  to <- place(lines[at$line2], at$col2)
  part <- lines[at$line1:at$line2]
  part[length(part)] <- substr(part[length(part)], 1L, to)
  part[1L] <- substr(part[1L], from, nchar(part[1L]))
  paste(part, collapse = "\n")
}

# The character a column of the parse data names: the parser counts a tab to the next multiple of eight.
place <- function(line, column) {
  if (!grepl("\t", line, fixed = TRUE)) {
    return(column)
  }
  shown <- 0L
  chars <- strsplit(line, "")[[1L]]
  for (i in seq_along(chars)) {
    shown <- if (chars[i] == "\t") (shown %/% 8L + 1L) * 8L else shown + 1L
    if (shown >= column) {
      return(i)
    }
  }
  length(chars)
}

# A token as the comparison reads it: a string by its value, `=` as `<-` where it assigns.
token_text <- function(token, text) {
  if (token == "STR_CONST") {
    value <- tryCatch(eval(parse(text = text, keep.source = FALSE)[[1L]]), error = function(e) text)
    return(encodeString(value, quote = "\""))
  }
  if (token == "EQ_ASSIGN") "<-" else text
}

# The statements of a file, in the order they are written. Each has the tokens that are its own: those of the statements
# nested in it belong to them. A function's header is a statement too, which runs when the function is called, and so is
# each default argument, which runs when it is used.
#   statements: line, last (lines), depth, kind (its place in the statement around it), fun (the function it is in),
#               marked (0 where a mark can't go), text
#   marks:      line, column, text, order: what to write into the file
#   tokens:     text, line: every token in order, for the first difference between two files
statements <- function(path) {
  lines <- readLines(path, warn = FALSE, encoding = "UTF-8")
  d <- parse_data(lines)
  if (is.null(d)) {
    return(gathered(list(), list(), character(), integer(), integer()))
  }
  d <- d[order(d$line1, d$col1, -d$line2, -d$col2, d$terminal), ]
  row_of <- match(d$parent, d$id)
  children <- unname(split(seq_len(nrow(d)), factor(d$parent, levels = unique(d$parent))))
  place_of <- match(d$id, unique(d$parent))
  d <- as.list(d)
  kids <- function(i) if (!is.na(place_of[i])) children[[place_of[i]]]

  # What was found, each kept in vectors of its own that are changed in place: a statement's text is its pieces.
  rows <- marks <- list()
  size <- 2L * length(d$token) + 2L
  piece <- character(size)
  of <- from <- integer(size)
  used <- 0L

  open <- function(i, kind, depth, fun, marked, line = d$line1[i], last = d$line2[i]) {
    k <- length(rows) + 1L
    rows[[k]] <<- list(line = line, last = last, depth = depth, kind = kind, fun = fun, marked = marked)
    k
  }
  # line: 0 for a piece that isn't one of the file's tokens.
  add <- function(k, text, line = 0L) {
    used <<- used + 1L
    piece[used] <<- text
    of[used] <<- k
    from[used] <<- line
  }
  own <- function(k, i) add(k, token_text(d$token[i], d$text[i]), d$line1[i])
  mark <- function(line, column, text, order) {
    marks[[length(marks) + 1L]] <<- list(line = line, column = column, text = text, order = order)
  }
  call_mark <- function(k) paste0(MARK, "(", k, "L); ")
  braces <- function(i) length(kids(i)) && d$token[kids(i)[1L]] == "'{'"

  # A statement of its own. wrap: it has no braces around it, so its mark brings them.
  statement <- function(i, kind, at, wrap) {
    k <- open(i, kind, at$depth, at$fun, at$marks)
    if (at$marks) {
      mark(d$line1[i], d$col1[i], paste0(if (wrap) "{ ", call_mark(k)), 2L)
      if (wrap) mark(d$line2[i], d$col2[i] + 1L, " }", 1L)
    }
    walk(i, k, at)
  }
  # Braces that are no branch, loop or function body: their statement has the number of statements in them.
  block <- function(i, k, at) {
    count <- sum(!d$terminal[kids(i)])
    add(k, paste0("{", count, "}"))
    inside(i, "braces", at)
  }
  # The statements inside braces, one level deeper.
  inside <- function(i, kind, at) {
    at$depth <- at$depth + 1L
    for (j in kids(i)) {
      if (!d$terminal[j]) statement(j, kind, at, wrap = FALSE)
    }
  }
  # A branch, a loop's body or a switch arm.
  part <- function(i, kind, at) {
    at$braces <- TRUE
    if (braces(i)) {
      inside(i, kind, at)
    } else {
      at$depth <- at$depth + 1L
      statement(i, kind, at, wrap = TRUE)
    }
  }
  # A function literal: its header, its defaults, then its body.
  literal <- function(i, k, at) {
    all <- kids(i)
    body <- all[length(all)]
    at$braces <- TRUE
    at$fun <- named(i, at$fun)
    header <- open(i, "function", at$depth, at$fun, at$marks, last = d$line1[body])
    for (j in all[-length(all)]) {
      if (d$terminal[j]) own(header, j) else default(j, all, at)
    }
    if (at$marks) {
      if (braces(body)) {
        mark(d$line1[body], d$col1[body] + 1L, paste0(" ", call_mark(header)), 3L)
      } else {
        mark(d$line1[body], d$col1[body], paste0("{ ", call_mark(header)), 1.5)
        mark(d$line2[body], d$col2[body] + 1L, " }", 1L)
      }
    }
    part(body, "body", at)
  }
  # A default argument, with its argument's name.
  default <- function(i, all, at) {
    at$depth <- at$depth + 1L
    k <- open(i, "default", at$depth, at$fun, at$marks)
    name <- max(all[all < i & d$token[all] == "SYMBOL_FORMALS"])
    add(k, d$text[name])
    add(k, "=")
    if (at$marks) {
      mark(d$line1[i], d$col1[i], paste0("{ ", call_mark(k)), 2L)
      mark(d$line2[i], d$col2[i] + 1L, " }", 1L)
    }
    walk(i, k, at)
  }
  # The name a function literal is given by an assignment; any other is reported as part of the function around it.
  named <- function(i, otherwise) {
    parent <- row_of[i]
    if (is.na(parent)) {
      return(otherwise)
    }
    around <- kids(parent)
    before <- around[around < i]
    if (length(before) < 2L || !d$token[before[length(before)]] %in% c("LEFT_ASSIGN", "EQ_ASSIGN")) {
      return(otherwise)
    }
    name <- before[length(before) - 1L]
    if (!d$terminal[name]) {
      name <- kids(name)[1L]
    }
    if (d$token[name] %in% c("SYMBOL", "STR_CONST")) d$text[name] else otherwise
  }
  called <- function(i) {
    first <- kids(i)[1L]
    if (d$terminal[first]) {
      return("")
    }
    inner <- kids(first)
    hit <- inner[d$token[inner] == "SYMBOL_FUNCTION_CALL"]
    if (length(hit) == 1L) d$text[hit] else ""
  }

  # Gives every token under node i to statement k, and opens the statements nested in it.
  #   at: depth, fun, marks (whether marks may go here), braces (whether braces here run as they are written)
  walk <- function(i, k, at) {
    if (d$terminal[i]) {
      return(own(k, i))
    }
    all <- kids(i)
    tokens <- d$token[all]
    piped <- isTRUE(at$piped)
    at$piped <- FALSE
    if (tokens[1L] == "'{'") {
      at$marks <- at$marks && at$braces
      return(block(i, k, at))
    }
    if (tokens[1L] == "IF") {
      other <- which(tokens == "ELSE")
      for (j in seq_along(all)) {
        if (j == 5L) {
          part(all[j], "then", at)
        } else if (length(other) && j == other + 1L) {
          part(all[j], "else", at)
        } else {
          walk(all[j], k, at)
        }
      }
      return(invisible())
    }
    if (tokens[1L] %in% c("FOR", "WHILE", "REPEAT")) {
      for (j in all[-length(all)]) {
        walk(j, k, at)
      }
      return(part(all[length(all)], "loop", at))
    }
    if (tokens[1L] %in% c("FUNCTION", "'\\\\'")) {
      return(literal(i, k, at))
    }
    if ("'~'" %in% tokens) {
      at$marks <- FALSE
    }
    if (length(all) > 1L && tokens[2L] %in% c("'('", "'['", "LBB")) {
      return(arguments(i, k, at, piped))
    }
    special <- which(tokens == "SPECIAL")
    for (j in seq_along(all)) {
      here <- at
      if (length(special)) {
        here$braces <- at$braces && d$text[all[special[1L]]] %in% RUNS_RIGHT
      }
      before <- if (j > 1L) all[j - 1L] else 0L
      here$piped <- before > 0L && (d$token[before] == "PIPE" || d$text[before] %in% PIPES)
      walk(all[j], k, here)
    }
    invisible()
  }
  # A call's arguments, or what is between a pair of brackets.
  arguments <- function(i, k, at, piped) {
    all <- kids(i)
    name <- if (d$token[all[2L]] == "'('") called(i) else ""
    if (name %in% QUOTES) {
      at$marks <- FALSE
    }
    at$braces <- at$braces && name %in% RUNS_BRACES
    arms <- if (name == "switch") arms_of(all, piped) else integer()
    for (j in all) {
      if (j %in% arms) part(j, "arm", at) else walk(j, k, at)
    }
    invisible()
  }
  # The arms of a switch(): every argument but the value it chooses by, which is EXPR, or the first; after a pipe it is
  # what the pipe gives, unless the call names it.
  arms_of <- function(all, piped) {
    values <- all[!d$terminal[all]][-1L]
    names <- vapply(values, function(j) {
      before <- all[all < j]
      n <- length(before)
      if (n > 1L && d$token[before[n]] == "EQ_SUB") d$text[before[n - 1L]] else ""
    }, "")
    if ("EXPR" %in% names) {
      return(values[names != "EXPR"])
    }
    if (!length(values) || piped && !identical(whole(values[1L]), ".")) values else values[-1L]
  }
  # The text of a node that is one token, or "".
  whole <- function(i) {
    inner <- kids(i)
    if (length(inner) == 1L && d$terminal[inner]) d$text[inner] else ""
  }

  at <- list(depth = 0L, fun = "", marks = TRUE, braces = TRUE)
  for (i in which(d$parent == 0L)) {
    if (!d$terminal[i]) statement(i, "top", at, wrap = FALSE)
  }
  found <- seq_len(used)
  gathered(rows, marks, piece[found], of[found], from[found])
}

# The statements, marks and tokens as tables. piece, of, line: each piece of a statement's text, the statement it is
# part of, and its line, 0 for one that isn't a token.
gathered <- function(rows, marks, piece, of, line) {
  bind <- function(rows, names) {
    columns <- lapply(names, function(n) unlist(lapply(rows, `[[`, n)))
    as.data.frame(stats::setNames(columns, names), stringsAsFactors = FALSE)
  }
  texts <- split(piece, factor(of, levels = seq_along(rows)))
  list(
    rows = if (length(rows)) {
      cbind(
        bind(rows, c("line", "last", "depth", "kind", "fun", "marked")),
        text = vapply(texts, paste, "", collapse = " ")
      )
    },
    marks = if (length(marks)) bind(marks, c("line", "column", "text", "order")),
    tokens = data.frame(text = piece[line > 0L], line = line[line > 0L], stringsAsFactors = FALSE)
  )
}

# The file's lines with its marks written in, each mark's number raised by `first`.
marked <- function(lines, marks, first) {
  marks$at <- mapply(function(l, c) place(lines[l], c - 1L) + 1L, marks$line, marks$column)
  marks$at[marks$column == 1L] <- 1L
  marks <- marks[order(marks$line, marks$at, marks$order), ]
  numbers <- regmatches(marks$text, regexpr("[0-9]+(?=L\\))", marks$text, perl = TRUE))
  has <- grepl("[0-9]L)", marks$text, fixed = FALSE)
  raised <- paste0(as.integer(numbers) + first, "L)")
  marks$text[has] <- mapply(function(t, r) sub("[0-9]+L\\)", r, t), marks$text[has], raised)
  for (l in unique(marks$line)) {
    here <- marks[marks$line == l, ]
    cuts <- c(1L, here$at, nchar(lines[l]) + 1L)
    pieces <- substring(lines[l], cuts[-length(cuts)], cuts[-1L] - 1L)
    lines[l] <- paste0(pieces, c(here$text, ""), collapse = "")
  }
  lines
}

# The code with its marks taken out again, to compare with the original. Braces that hold a mark and one statement came
# with the mark when `wraps` has the mark's number.
unmarked <- function(e, wraps) {
  is_mark <- function(x) is.call(x) && identical(x[[1L]], as.name(MARK))
  if (is.expression(e)) {
    keep <- !vapply(as.list(e), is_mark, NA)
    return(as.expression(lapply(as.list(e)[keep], unmarked, wraps)))
  }
  if (is.pairlist(e)) {
    return(as.pairlist(lapply(as.list(e), unmarked, wraps)))
  }
  if (!is.call(e)) {
    return(e)
  }
  if (is_brace(e)) {
    parts <- as.list(e)
    marks <- vapply(parts, is_mark, NA)
    came <- any(vapply(parts[marks], function(m) m[[2L]] %in% wraps, NA))
    parts <- parts[!marks]
    if (came && length(parts) == 2L) {
      return(unmarked(parts[[2L]], wraps))
    }
    e <- as.call(parts)
  }
  for (i in seq_along(e)) {
    if (is.call(e[[i]]) || is.pairlist(e[[i]])) e[i] <- list(unmarked(e[[i]], wraps))
  }
  e
}

list_statements <- function(path, target, job, first) {
  found <- tryCatch(statements(path), error = function(e) conditionMessage(e))
  if (is.character(found)) {
    emit("unreadable", job, found)
    return(first)
  }
  rows <- found$rows
  if (is.null(rows)) {
    return(first)
  }
  if (nzchar(target)) {
    lines <- readLines(path, warn = FALSE, encoding = "UTF-8")
    new <- if (is.null(found$marks)) lines else marked(lines, found$marks, first)
    wraps <- which_wrap(found$marks) + first
    original <- parse(text = lines, keep.source = FALSE, encoding = "UTF-8")
    back <- tryCatch(
      unmarked(parse(text = new, keep.source = FALSE, encoding = "UTF-8"), wraps),
      error = function(e) NULL
    )
    if (identical(back, original)) {
      con <- file(target, "wb")
      writeLines(enc2utf8(new), con, useBytes = TRUE)
      close(con)
    } else {
      rows$marked <- FALSE
    }
  } else {
    rows$marked <- FALSE
  }
  n <- nrow(rows)
  can_mark <- as.integer(rows$marked)
  row <- list("statement", job, first + seq_len(n), rows$line, rows$last, can_mark, rows$depth, rows$kind, rows$fun)
  cat(paste0(do.call(paste, c(lapply(c(row, list(rows$text)), escaped), sep = "\t")), "\n"), sep = "")
  first + n
}

# The numbers of the marks that bring their own braces.
which_wrap <- function(marks) {
  own <- marks$text[startsWith(marks$text, "{ ")]
  as.integer(sub("^\\{ .*\\(([0-9]+)L\\); $", "\\1", own))
}

main <- function(args) {
  use_utf8()
  jobs <- strsplit(paste0(readLines(args[2L], encoding = "UTF-8"), "\t."), "\t", fixed = TRUE)
  first <- if (length(args) > 2L) as.integer(args[3L]) else 0L
  for (job in seq_along(jobs)) {
    a <- jobs[[job]][1L]
    b <- jobs[[job]][2L]
    if (args[1L] == "same") {
      emit("compared", job, compare(a, b))
    } else {
      first <- list_statements(a, b, job, first)
    }
  }
}

main(commandArgs(TRUE))
