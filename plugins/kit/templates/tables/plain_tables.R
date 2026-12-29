# The paper's tables as plain data, written by research-kit's plain tables file (plain tables spec). The project owns
# this file and may edit it. A library function returns a table's numbers with their layout. A driver builds the style
# once, with plain_table_style(param, param_path), and writes each table with write_plain_table(table, path, style).
# A plain table has one row per number the table prints, unrounded, and the layout says where and how each one prints.
# plain_table() refuses a number the layout has no place for, and a place that has no number. The caption and the notes
# are in the manuscript, where \tabnotes and \starlegend come from table_commands.tex, written beside the tables.
# The table writer in the same library (tex_tables.R) formats every number. Base R only, so the paper's replication
# code needs no package for it. In a package, the #' lines are roxygen's titles, texts and export tags.

# This file's own settings in analysis/params.yml; the style's fields drop the table_ prefix.
.plain_tables_settings <- c("table_numbers_folder", "table_below_size", "table_row_gap", "table_interval_units")
.plain_tables_commands_file <- "table_commands.tex" # literal: the manuscript loads it by this name
.plain_tables_commands_first_line <- paste(
  "% write_plain_table() writes this file from the table_* settings in analysis/params.yml;",
  "change them there."
)
.plain_tables_max_places <- 10L # literal: how many places an error lists
.plain_tables_max_decimals <- 6L # literal: the most decimals the table writer prints

# The plain table's columns, in the order the saved numbers have them.
.plain_tables_keys <- c("panel", "row", "column", "part")
.plain_tables_numbers <- c("value", "std_error", "p_value", "interval_low", "interval_high")
.plain_tables_words <- c("text", "tex")
.plain_tables_columns <- c(.plain_tables_keys, .plain_tables_numbers, .plain_tables_words)

# What a cell's form can print, and the columns each needs.
.plain_tables_prints <- list(
  value = "value",
  se = "std_error",
  interval = c("interval_low", "interval_high"),
  p = "p_value",
  none = character()
)
.plain_tables_joins <- c(arrow = "$\\rightarrow$", comma = ", ", slash = "/")
.plain_tables_rules <- list(space = "\\addlinespace", line = "\\midrule", none = character())
# The form a table starts from; each narrower form replaces the fields it sets.
.plain_tables_first_form <- list(
  decimals = NULL,
  prefix = "",
  suffix = "",
  plus = FALSE,
  stars = FALSE,
  show = "value",
  beside = "none",
  below = "none",
  parts = character(),
  join = NULL
)

# LaTeX that would break the table around it: a line end, an unescaped mark, or a table's own commands.
.plain_tables_bad_tex <- paste0(
  "\\\\\\\\|[\\r\\n]|(?<!\\\\)[%#&]",
  "|\\\\(?:toprule|midrule|bottomrule|cmidrule|hline|cline|addlinespace|multicolumn|multirow|makecell|tabularnewline)",
  "(?![A-Za-z])",
  "|\\\\begin\\s*\\{(?:tabular[xy*]?|longtable|table\\*?|sidewaystable|threeparttable)\\}"
)
.plain_tables_bad_tex_words <- "an unescaped %, # or &, a line break, \\\\ or table LaTeX"

# What each argument of a layout function has to be, in words.
.plain_tables_arguments <- c(
  key = "text",
  width = "text",
  stub_width = "text",
  prefix = "text",
  suffix = "text",
  plus = "true or false",
  stars = "true or false",
  indent = "true or false",
  decimals = paste("a whole number from 0 to", .plain_tables_max_decimals),
  title = "one piece of LaTeX",
  label = "LaTeX, or a list of lines",
  stub = "LaTeX, or a list of lines",
  parts = "keys",
  blank = "keys",
  form = "made by layout_form()",
  forms = "made by layout_form(), each named by a column's or a group's key",
  columns = "a list made by layout_column() and layout_group(), with one or more in it",
  rows = "a list made by layout_row()",
  panels = "a list made by layout_panel()"
)
.plain_tables_choices <- list(
  show = c("value", "se", "interval", "p"),
  beside = c("se", "interval", "p", "none"),
  below = c("se", "interval", "p", "none"),
  join = names(.plain_tables_joins),
  align = c("l", "c", "r"),
  font = c("italic", "bold"),
  above = c("space", "line")
)
.plain_tables_needed <- c("layout_column key", "layout_row key", "layout_panel key", "layout_group columns")

# -- the layout -------------------------------------------------------------------------------------------------------

#' How a cell prints.
#'
#' A field left out comes from the wider form: the table's, the panel's, the column's, the row's, then the row's form
#' for that column. decimals: for the value, its SE and its interval. prefix, suffix: plain text around the digits, as a
#' dollar sign or a k, on an interval's bounds only when table_interval_units is true. plus: a + on a positive value.
#' stars: the value's stars, from its p-value. show: "value", or "se", "interval" or "p" for a column of its own.
#' beside, below: "se", "interval", "p" or "none", after the value in its cell or on the line under it. parts: the keys
#' of a cell's numbers in order, or "none" for one number. join: "arrow", "comma" or "slash", between the parts.
#' @export
layout_form <- function(
  ...,
  decimals = NULL,
  prefix = NULL,
  suffix = NULL,
  plus = NULL,
  stars = NULL,
  show = NULL,
  beside = NULL,
  below = NULL,
  parts = NULL,
  join = NULL
) {
  if (identical(show, "p") && !is.null(decimals)) {
    stop("layout_form: a p-value has the decimals of table_p_decimals; leave out decimals", call. = FALSE)
  }
  given <- list(
    decimals = decimals,
    prefix = prefix,
    suffix = suffix,
    plus = plus,
    stars = stars,
    show = show,
    beside = beside,
    below = below,
    parts = parts,
    join = join
  )
  .plain_tables_make_piece("layout_form", given, ...)
}

#' A column and its heading.
#'
#' label: LaTeX, or a vector or a list of lines. align: "l", "c" (the default) or "r". width: a LaTeX length, for a
#' column of paragraphs aligned at the left.
#' @export
layout_column <- function(key, label, ..., form = NULL, align = NULL, width = NULL) {
  if (!is.null(align) && !is.null(width)) {
    stop("layout_column: a column with a width is aligned at the left; leave out align", call. = FALSE)
  }
  given <- list(key = key, label = label, form = form, align = align, width = width)
  .plain_tables_make_piece("layout_column", given, ...)
}

#' A heading over columns or groups, with a rule under it.
#'
#' With a key, one cell may span the group's columns. Without a label (NULL) it only gives its columns that key.
#' @export
layout_group <- function(label, columns, ..., key = NULL) {
  .plain_tables_make_piece("layout_group", list(label = label, columns = columns, key = key), ...)
}

#' A row and its label, LaTeX or a vector or a list of lines.
#'
#' forms: a list with a form for single columns or groups in which the row has a cell, by key. font: "italic" or "bold".
#' above: "space" or "line". blank: the keys of the columns or groups the row leaves empty.
#' @export
layout_row <- function(
  key,
  label,
  ...,
  form = NULL,
  forms = NULL,
  indent = NULL,
  font = NULL,
  above = NULL,
  blank = NULL
) {
  given <- list(
    key = key,
    label = label,
    form = form,
    forms = forms,
    indent = indent,
    font = font,
    above = above,
    blank = blank
  )
  .plain_tables_make_piece("layout_row", given, ...)
}

#' A panel: its title across the table, then its rows (an empty list for a title over further panels).
#'
#' columns, stub: the panel's own headings; without them the headings printed last apply. font: "italic" (the default),
#' "bold" or "none", for the title. above: "space", "line" or "none".
#' @export
layout_panel <- function(
  key,
  title,
  rows,
  ...,
  columns = NULL,
  stub = NULL,
  form = NULL,
  font = NULL,
  above = NULL
) {
  if (!is.null(stub) && is.null(columns)) {
    stop("layout_panel: a stub is part of a panel's own headings; give columns too", call. = FALSE)
  }
  given <- list(
    key = key,
    title = title,
    rows = rows,
    columns = columns,
    stub = stub,
    form = form,
    font = font,
    above = above
  )
  .plain_tables_make_piece("layout_panel", given, ...)
}

# The piece of the layout that the function `maker` returns: its name and its arguments, each checked. `...` is what the
# caller gave without a full name, which R would otherwise take silently.
.plain_tables_make_piece <- function(maker, arguments, ...) {
  if (...length()) {
    named <- names(list(...))
    named <- named[nzchar(named)]
    fault <- if (length(named)) {
      paste("no argument named", paste(named, collapse = ", "))
    } else {
      "an argument without a name"
    }
    stop(maker, ": ", fault, "; give each argument after the first ones by its full name", call. = FALSE)
  }
  checked <- Map(function(name, value) .plain_tables_check_argument(maker, name, value), names(arguments), arguments)
  structure(c(list(maker = maker), checked), class = "plain_tables_layout")
}

# Whether x is one piece of text; an empty one counts only when `empty` is TRUE.
.plain_tables_is_text <- function(x, empty = FALSE) {
  is.character(x) && length(x) == 1L && !is.na(x) && (empty || nzchar(x))
}

# Whether x is lines of LaTeX: a vector of text, or a list of single texts.
.plain_tables_is_lines <- function(x) {
  is_list <- is.list(x) && all(vapply(x, .plain_tables_is_text, NA, empty = TRUE))
  is_list || (is.character(x) && !anyNA(x))
}

# Whether x is a list of the pieces that the functions `makers` make.
.plain_tables_is_list <- function(x, makers) {
  is.list(x) &&
    !inherits(x, "plain_tables_layout") &&
    all(vapply(x, function(item) inherits(item, "plain_tables_layout") && item$maker %in% makers, NA))
}

# Whether a value fits the argument `name` of a layout function.
.plain_tables_fits <- function(name, value) {
  is_form <- function(x) .plain_tables_is_list(list(x), "layout_form")
  switch(
    name,
    key = ,
    width = ,
    stub_width = .plain_tables_is_text(value),
    prefix = ,
    suffix = ,
    title = .plain_tables_is_text(value, empty = TRUE),
    plus = ,
    stars = ,
    indent = isTRUE(value) || isFALSE(value),
    decimals = is.numeric(value) &&
      length(value) == 1L &&
      isTRUE(value >= 0 && value <= .plain_tables_max_decimals && value %% 1 == 0),
    label = ,
    stub = .plain_tables_is_lines(value),
    parts = ,
    blank = is.character(value) && !anyNA(value) && all(nzchar(value)),
    form = is_form(value),
    forms = .plain_tables_is_list(value, "layout_form") && sum(nzchar(names(value))) == length(value),
    columns = .plain_tables_is_list(value, c("layout_column", "layout_group")) && length(value) > 0L,
    rows = .plain_tables_is_list(value, "layout_row"),
    panels = .plain_tables_is_list(value, "layout_panel")
  )
}

# An argument of the function `maker`, checked: labels and stubs as lines, lists of keys as vectors, decimals as an
# integer, and NULL for an argument that isn't set.
.plain_tables_check_argument <- function(maker, name, value) {
  choices <- c(.plain_tables_choices[[name]], if (maker == "layout_panel") "none")
  is_choice <- name %in% names(.plain_tables_choices)
  if (is.null(value) && !paste(maker, name) %in% .plain_tables_needed) {
    return(if (name %in% c("label", "title")) character())
  }
  if (!(if (is_choice) .plain_tables_is_text(value) && value %in% choices else .plain_tables_fits(name, value))) {
    what <- if (is_choice) paste("one of", paste(choices, collapse = ", ")) else .plain_tables_arguments[[name]]
    shown <- if (.plain_tables_is_text(value, empty = TRUE)) paste0(", not \"", value, "\"") else ""
    stop(maker, ": ", name, " has to be ", what, shown, call. = FALSE)
  }
  if (name %in% c("label", "stub", "title")) {
    return(.plain_tables_check_lines(paste0(maker, ": ", name), unlist(value)))
  }
  if (name %in% c("parts", "blank", "forms")) {
    keys <- if (name == "forms") names(value) else value
    for (key in .plain_tables_list_repeats(keys)) {
      stop(maker, ": ", name, " has the key \"", key, "\" twice", call. = FALSE)
    }
  }
  if (name == "decimals") {
    return(as.integer(value))
  }
  if (name == "parts" && identical(value, "none")) character() else value
}

# The lines of a label, a stub or a title, none when they are all empty; `where` names them in an error.
.plain_tables_check_lines <- function(where, lines) {
  for (line in lines[grepl(.plain_tables_bad_tex, lines, perl = TRUE)]) {
    stop(
      where,
      " \"",
      line,
      "\" has ",
      .plain_tables_bad_tex_words,
      "; escape plain text with tex_text() or table_label(), and give several lines as a list",
      call. = FALSE
    )
  }
  if (any(nzchar(lines))) lines else character()
}

# -- the plain table --------------------------------------------------------------------------------------------------

#' A table before any LaTeX: its numbers and its layout, checked against each other.
#'
#' cells: one row per number or text, as a data frame or a list of data frames, which may have different columns. The
#' columns are row and column (keys of the layout, required), panel and part (keys, where the layout has them), value,
#' std_error, p_value, interval_low and interval_high (in the unit the table prints), text (plain) and tex (LaTeX).
#' columns: the headings, unless the first panel has its own. rows or panels: the rows. stub: the heading of the label
#' column. stub_width: a LaTeX length for that column. form: how every cell prints unless a narrower form says
#' otherwise. An error names each place where the numbers and the layout disagree.
#' @export
plain_table <- function(
  cells,
  ...,
  columns = NULL,
  rows = NULL,
  panels = NULL,
  stub = NULL,
  stub_width = NULL,
  form = NULL
) {
  given <- list(columns = columns, rows = rows, panels = panels, stub = stub, stub_width = stub_width, form = form)
  given <- .plain_tables_make_piece("plain_table", given, ...)
  headings <- if (!is.null(given$columns)) .plain_tables_read_headings(given$columns)
  panels <- .plain_tables_lay_out_panels(given, headings)
  column_types <- .plain_tables_read_types(headings, panels)
  cells <- .plain_tables_read_cells(cells)
  .plain_tables_check_keys(cells, panels)
  .plain_tables_check_coverage(cells, panels)
  .plain_tables_check_form_keys(cells, panels)
  panels <- lapply(panels, function(panel) {
    panel$rows <- lapply(panel$rows, function(row) {
      row$places <- .plain_tables_list_places(panel, row, cells, form)
      row
    })
    panel
  })
  places <- .plain_tables_gather_places(panels)
  .plain_tables_check_forms(places)
  ordered <- cells[as.integer(unlist(lapply(places, `[[`, "numbers"))), , drop = FALSE]
  row.names(ordered) <- NULL
  structure(
    list(
      cells = ordered,
      column_types = c(if (is.null(stub_width)) "l" else paste0("p{", stub_width, "}"), column_types),
      headings = headings,
      stub = given$stub,
      panels = panels
    ),
    class = "plain_tables_table"
  )
}

# Stops with the fault and the places that have it, unless there are none.
.plain_tables_refuse <- function(fault, places) {
  if (length(places)) {
    shown <- places[seq_len(min(length(places), .plain_tables_max_places))]
    rest <- length(places) - length(shown)
    more <- if (rest > 0L) paste0("; and ", rest, " more") else ""
    stop("plain_table: ", fault, ": ", paste(shown, collapse = "; "), more, call. = FALSE)
  }
}

# Stops at the first fault in `faults`, one text or NA for each name in `names`, with every name that has it.
.plain_tables_refuse_each <- function(faults, names) {
  for (fault in unique(faults[!is.na(faults)])) {
    .plain_tables_refuse(fault, names[faults %in% fault])
  }
}

# Places in words, from vectors of their panels, rows, columns and parts, NA for those a place lacks:
# row "wage", column "later". None when one of the vectors is empty.
.plain_tables_name_places <- function(panel = NA, row = NA, column = NA, part = NA) {
  keys <- list(panel, row, column, part)
  if (!all(lengths(keys))) {
    return(character())
  }
  name_one <- function(...) {
    given <- !is.na(c(...))
    paste0(.plain_tables_keys[given], " \"", c(...)[given], "\"", collapse = ", ")
  }
  as.character(do.call(mapply, c(list(name_one), keys, USE.NAMES = FALSE)))
}

# The places of cells, in words.
.plain_tables_name_cells <- function(cells) {
  .plain_tables_name_places(cells$panel, cells$row, cells$column, cells$part)
}

# x, or `default` when x is NULL.
.plain_tables_fill <- function(x, default) if (is.null(x)) default else x

# The keys given more than once, each once, in the order in which they are first given.
.plain_tables_list_repeats <- function(keys) unique(keys[keys %in% keys[duplicated(keys)]])

# One field of every piece in a list, as text; NA where a piece lacks it.
.plain_tables_pick <- function(pieces, field) {
  vapply(pieces, function(piece) .plain_tables_fill(piece[[field]], NA_character_), "")
}

# The layout's panels, each with its headings (`headings`, its own or those printed last), whether they are its own
# (`own`), its stub and the space above it. given: plain_table()'s arguments. headings: the table's own, or NULL. A
# table without panels is one panel without a title, whose key is NA.
.plain_tables_lay_out_panels <- function(given, headings) {
  if ((length(given$rows) > 0L) == (length(given$panels) > 0L)) {
    stop("plain_table: give the table's rows or its panels, one of the two", call. = FALSE)
  }
  panels <- if (length(given$panels)) {
    given$panels
  } else {
    list(list(key = NA_character_, title = character(), rows = given$rows))
  }
  if (is.null(given$columns) == is.null(panels[[1L]]$columns)) {
    stop("plain_table: give columns to the table or to its first panel, one of the two", call. = FALSE)
  }
  repeats <- .plain_tables_list_repeats(.plain_tables_pick(panels, "key"))
  .plain_tables_refuse("a panel's key given twice", .plain_tables_name_places(panel = repeats))
  for (k in seq_along(panels)) {
    panel <- panels[[k]]
    own <- !is.null(panel$columns)
    if (own) {
      headings <- .plain_tables_read_headings(panel$columns)
    }
    before <- if (k > 1L) panels[[k - 1L]]
    panels[[k]]$headings <- headings
    panels[[k]]$own <- own
    panels[[k]]$stub <- .plain_tables_fill(panel$stub, given$stub)
    panels[[k]]$above <- .plain_tables_choose_space(panel, before)
  }
  .plain_tables_check_rows(panels)
  panels
}

# What is above a panel's title: "space", "line" or "none". before: the panel above it, or NULL.
.plain_tables_choose_space <- function(panel, before) {
  if (!is.null(panel$above)) {
    return(panel$above)
  }
  if (!length(before$rows)) {
    return("none")
  }
  if (is.null(panel$columns)) "space" else "line"
}

# One set of headings from its columns and groups. columns: every column from left to right. spans: the positions each
# key covers, counted from 1. group_keys: the keys that are a group's. bands: each group with a label, with its first
# and last position and the number of its line above the columns' own headings.
.plain_tables_read_headings <- function(pieces) {
  columns <- list()
  bands <- list()
  spans <- list()
  keys <- character()
  group_keys <- character()
  # Adds a column or a group, and returns how many heading lines its columns have above them.
  add <- function(piece) {
    first <- length(columns) + 1L
    line <- 0L
    is_group <- piece$maker == "layout_group"
    if (is_group) {
      # a group without a label prints no heading, so it takes no line
      line <- max(vapply(piece$columns, add, 0L)) + (length(piece$label) > 0L)
    } else {
      columns[[first]] <<- piece
    }
    if (is_group && length(piece$label)) {
      band <- list(label = piece$label, first = first, last = length(columns), line = line)
      bands[[length(bands) + 1L]] <<- band
    }
    if (!is.null(piece$key)) {
      keys <<- c(keys, piece$key)
      spans[[piece$key]] <<- first:length(columns)
      group_keys <<- c(group_keys, if (is_group) piece$key)
    }
    line
  }
  for (piece in pieces) {
    add(piece)
  }
  repeats <- .plain_tables_name_places(column = .plain_tables_list_repeats(keys))
  .plain_tables_refuse("a key given twice in one set of headings", repeats)
  list(columns = columns, bands = bands, spans = spans, group_keys = group_keys)
}

# Stops at a row's key given twice in a panel, and at a key in a row's forms or blank that its headings lack.
.plain_tables_check_rows <- function(panels) {
  repeats <- character()
  unknown <- character()
  for (panel in panels) {
    twice <- .plain_tables_list_repeats(.plain_tables_pick(panel$rows, "key"))
    repeats <- c(repeats, .plain_tables_name_places(panel$key, twice))
    for (row in panel$rows) {
      named <- c(names(row$forms), row$blank)
      named <- named[!named %in% names(panel$headings$spans)]
      unknown <- c(unknown, .plain_tables_name_places(panel$key, row$key, named))
    }
  }
  .plain_tables_refuse("a row's key given twice", repeats)
  .plain_tables_refuse("forms or blank has a key that no column or group of the row's headings has", unknown)
}

# The tabular's type for each data column: the table's own headings (or NULL) set it, then the widest panel's. Stops at
# a panel whose column sets another.
.plain_tables_read_types <- function(headings, panels) {
  # A column's type in a tabular, a letter or p{...} for a width; `unset` for a column that sets neither.
  name_type <- function(column, unset) {
    if (!is.null(column$width)) {
      paste0("p{", column$width, "}")
    } else if (is.null(column$align)) {
      unset
    } else {
      column$align
    }
  }
  columns_of <- lapply(panels, function(panel) panel$headings$columns)
  widest <- columns_of[[which.max(lengths(columns_of))]]
  first <- if (is.null(headings)) widest else headings$columns
  types <- vapply(c(first, widest[seq_along(widest) > length(first)]), name_type, "", unset = "c")
  differing <- lapply(panels[vapply(panels, `[[`, NA, "own")], function(panel) {
    columns <- panel$headings$columns
    set <- vapply(columns, name_type, "", unset = NA_character_)
    keys <- .plain_tables_pick(columns, "key")[which(set != types[seq_along(set)])]
    .plain_tables_name_places(panel = panel$key, column = keys)
  })
  .plain_tables_refuse("a column's align or width differs from the one the table has there", unlist(differing))
  types
}

# The plain table as a data frame with every column: text for the keys and words, numbers, NA for a missing value.
# Stops at what a row can't have, whatever the layout.
.plain_tables_read_cells <- function(cells) {
  frames <- .plain_tables_list_frames(cells)
  read <- list()
  faults <- list()
  for (name in .plain_tables_columns) {
    parts <- lapply(frames, function(frame) {
      .plain_tables_read_column(name, if (name %in% names(frame)) frame[[name]] else rep(NA, nrow(frame)))
    })
    values <- unlist(lapply(parts, `[[`, "values"))
    read[[name]] <- if (name %in% .plain_tables_numbers) as.numeric(values) else as.character(values)
    faults[[name]] <- as.character(unlist(lapply(parts, `[[`, "faults")))
  }
  cells <- as.data.frame(read, stringsAsFactors = FALSE)
  places <- .plain_tables_name_cells(cells)
  for (name in .plain_tables_columns) {
    named <- if (name %in% .plain_tables_keys) paste("cell", seq_along(places)) else places
    .plain_tables_refuse_each(faults[[name]], named)
  }
  .plain_tables_check_values(cells, places)
  cells
}

# The data frames of `cells`, one or a list of them, their column names checked.
.plain_tables_list_frames <- function(cells) {
  frames <- if (is.data.frame(cells)) list(cells) else cells
  if (!is.list(frames) || !all(vapply(frames, is.data.frame, NA))) {
    stop("plain_table: cells has to be a data frame, or a list of them", call. = FALSE)
  }
  for (frame in frames) {
    unknown <- setdiff(names(frame), .plain_tables_columns)
    if (length(unknown)) {
      has <- paste(.plain_tables_columns, collapse = ", ")
      stop("plain_table: cells has no column named ", paste(unknown, collapse = ", "), "; it has ", has, call. = FALSE)
    }
    for (name in .plain_tables_list_repeats(names(frame))) {
      stop("plain_table: cells has the column ", name, " twice", call. = FALSE)
    }
  }
  frames
}

# Which values of a column are missing. bit64 stores its NA as the bits of the number -0, which is.na() knows only when
# that package is loaded.
.plain_tables_is_missing <- function(x) {
  if (!inherits(x, "integer64")) {
    return(is.na(x))
  }
  bits <- unclass(x)
  !is.na(bits) & bits == 0 & 1 / bits < 0
}

# The column `name` of a data frame as values (text or numbers, NA for a missing one) and faults (what is wrong with
# each value, in words, or NA).
.plain_tables_read_column <- function(name, x) {
  is_number <- name %in% .plain_tables_numbers
  missing <- .plain_tables_is_missing(x)
  if (is.factor(x)) {
    x <- as.character(x)
  }
  fault <- if (is_number) {
    .plain_tables_find_type_fault(x)
  } else if (!is.character(x)) {
    "not text"
  } else {
    NA
  }
  values <- rep(NA, length(x))
  if (is.na(fault)) {
    # adding 0 turns a negative zero into zero, so the saved numbers have no -0
    values <- if (is_number) as.numeric(x) + 0 else enc2utf8(x)
  }
  if (name %in% .plain_tables_words && is.character(x)) {
    missing <- missing | x == ""
  }
  values[missing] <- NA
  faults <- ifelse(missing, if (name %in% c("row", "column")) "a missing key" else NA, fault)
  faults[is.infinite(values)] <- "an infinite value"
  list(values = values, faults = ifelse(is.na(faults), NA, paste0(name, ": ", faults)))
}

# Why a column's type isn't a number's, in words, or NA.
.plain_tables_find_type_fault <- function(x) {
  if (inherits(x, "integer64")) {
    return("integer64, which R prints wrongly here; convert it with as.numeric()")
  }
  if (is.character(x)) {
    return("text, not a number")
  }
  if (is.logical(x)) {
    return("true or false, not a number")
  }
  if (is.numeric(x)) NA else "not a number"
}

# Stops at what a cell can't have, whatever its form. places: the cells' places in words.
.plain_tables_check_values <- function(cells, places) {
  has_number <- rowSums(!is.na(cells[.plain_tables_numbers])) > 0
  has_text <- !is.na(cells$text)
  has_tex <- !is.na(cells$tex)
  faults <- list(
    "an interval with one bound" = is.na(cells$interval_low) != is.na(cells$interval_high),
    "an interval with its low bound above its high bound" = cells$interval_low > cells$interval_high,
    "a negative std_error" = cells$std_error < 0,
    "a p_value outside 0 to 1" = cells$p_value < 0 | cells$p_value > 1,
    "both text and tex" = has_text & has_tex,
    "a number and a text in one cell" = has_number & (has_text | has_tex),
    "a line break in text" = has_text & grepl("[\r\n]", cells$text)
  )
  faults[[paste("tex has", .plain_tables_bad_tex_words)]] <- has_tex &
    grepl(.plain_tables_bad_tex, cells$tex, perl = TRUE)
  for (fault in names(faults)) {
    .plain_tables_refuse(fault, places[which(faults[[fault]])])
  }
}

# Stops at a cell whose keys the layout lacks, and at two cells with the same keys.
.plain_tables_check_keys <- function(cells, panels) {
  places <- .plain_tables_name_cells(cells)
  at <- match(cells$panel, .plain_tables_pick(panels, "key"))
  .plain_tables_refuse("a cell's panel is not in the layout", places[is.na(at)])
  row_keys <- lapply(panels, function(panel) .plain_tables_pick(panel$rows, "key"))
  has_row <- mapply(function(key, k) key %in% row_keys[[k]], cells$row, at)
  .plain_tables_refuse("a cell's row is not in the layout", places[!as.logical(has_row)])
  has_column <- mapply(function(key, k) key %in% names(panels[[k]]$headings$spans), cells$column, at)
  .plain_tables_refuse("a cell's column is not in the layout", places[!as.logical(has_column)])
  .plain_tables_refuse("two cells for one place", .plain_tables_list_repeats(places))
}

# The numbers of the cells in one row of one panel. The panel of a table without panels has the key NA, as its cells do.
.plain_tables_find_cells <- function(cells, panel, row) which(cells$panel %in% panel$key & cells$row == row$key)

# Stops at a place under two cells, a place with a cell that its row leaves blank, and a place with neither.
.plain_tables_check_coverage <- function(cells, panels) {
  read_row <- function(panel, row) {
    spans <- panel$headings$spans
    positions <- seq_along(panel$headings$columns)
    covered <- unlist(spans[unique(cells$column[.plain_tables_find_cells(cells, panel, row)])])
    data.frame(
      place = .plain_tables_name_places(panel$key, row$key, .plain_tables_pick(panel$headings$columns, "key")),
      count = vapply(positions, function(k) sum(covered == k), 0),
      blank = positions %in% unlist(spans[row$blank]),
      stringsAsFactors = FALSE
    )
  }
  rows <- lapply(panels, function(panel) lapply(panel$rows, function(row) read_row(panel, row)))
  grid <- do.call(rbind, unlist(rows, recursive = FALSE))
  .plain_tables_refuse("a spanning cell over a place that has another cell", grid$place[grid$count > 1])
  .plain_tables_refuse("a cell at a place its row leaves blank", grid$place[grid$count > 0 & grid$blank])
  .plain_tables_refuse("a place in the layout with no cell", grid$place[grid$count == 0 & !grid$blank])
}

# Stops at a key in a row's forms at which the row has no cell, since that form would change no number.
.plain_tables_check_form_keys <- function(cells, panels) {
  split <- character()
  idle <- character()
  for (panel in panels) {
    spans <- panel$headings$spans
    for (row in panel$rows) {
      given <- unique(cells$column[.plain_tables_find_cells(cells, panel, row)])
      unused <- setdiff(names(row$forms), given)
      has_inside <- vapply(
        unused,
        function(key) any(vapply(spans[given], function(k) all(k %in% spans[[key]]), NA)),
        NA
      )
      is_split <- has_inside & unused %in% panel$headings$group_keys
      split <- c(split, .plain_tables_name_places(panel$key, row$key, unused[is_split]))
      idle <- c(idle, .plain_tables_name_places(panel$key, row$key, unused[!is_split]))
    }
  }
  .plain_tables_refuse(
    "forms has a group's key, but no cell of the row spans the group (name the group's columns instead)",
    split
  )
  .plain_tables_refuse("forms has a key at which the row has no cell of its own", idle)
}

# A row's places from left to right. Each has its first position, its number of columns, whether it spans a group, its
# form, and its cells in the order of the form's parts, each a list with the plain table's columns; `numbers` are the
# cells' row numbers in `cells`.
.plain_tables_list_places <- function(panel, row, cells, table_form) {
  headings <- panel$headings
  here <- .plain_tables_find_cells(cells, panel, row)
  lapply(names(headings$spans)[names(headings$spans) %in% cells$column[here]], function(key) {
    positions <- headings$spans[[key]]
    is_group <- key %in% headings$group_keys
    column_form <- if (!is_group) headings$columns[[positions[[1L]]]]$form
    form <- .plain_tables_settle_form(list(table_form, panel$form, column_form, row$form, row$forms[[key]]))
    numbers <- here[cells$column[here] == key]
    numbers <- numbers[order(match(cells$part[numbers], form$parts))]
    list(
      first = positions[[1L]],
      count = length(positions),
      is_group = is_group,
      form = form,
      numbers = numbers,
      cells = lapply(numbers, function(i) as.list(cells[i, ]))
    )
  })
}

# Every place of a table's panels, in the layout's order.
.plain_tables_gather_places <- function(panels) {
  rows <- unlist(lapply(panels, `[[`, "rows"), recursive = FALSE)
  unlist(lapply(rows, `[[`, "places"), recursive = FALSE)
}

# One form with every field, from the widest to the narrowest of `forms`, each of them a form or NULL. Every cell has at
# least one part: the part NA, when the forms name none.
.plain_tables_settle_form <- function(forms) {
  settled <- .plain_tables_first_form
  for (form in forms) {
    set <- Filter(Negate(is.null), unclass(form))
    settled[names(set)] <- set
  }
  if (settled$show != "value") {
    settled[c("stars", "beside", "below")] <- list(FALSE, "none", "none")
  }
  if (!length(settled$parts)) {
    settled$parts <- NA_character_
  }
  settled
}

# Stops at a form with parts that can't print, at a cell whose part its form lacks or a part without a cell, and at a
# cell whose numbers aren't those its form prints.
.plain_tables_check_forms <- function(places) {
  forms <- lapply(places, `[[`, "form")
  keys <- lapply(places, function(place) place$cells[[1L]][c("panel", "row", "column")])
  named <- vapply(keys, function(key) .plain_tables_name_places(key$panel, key$row, key$column), "")
  has_parts <- vapply(forms, function(form) !anyNA(form$parts), NA)
  has_extra <- vapply(forms, function(form) form$beside != "none" || form$below != "none", NA)
  has_join <- vapply(forms, function(form) !is.null(form$join), NA)
  .plain_tables_refuse("a form with parts has a beside or below other than none", named[has_parts & has_extra])
  .plain_tables_refuse("a form with parts has no join", named[has_parts & !has_join])
  cells <- unlist(lapply(places, `[[`, "cells"), recursive = FALSE)
  cell_forms <- rep(forms, lengths(lapply(places, `[[`, "cells")))
  names_of <- vapply(cells, .plain_tables_name_cells, "")
  is_unknown <- !as.logical(mapply(function(cell, form) cell$part %in% form$parts, cells, cell_forms))
  lacks_part <- is.na(.plain_tables_pick(cells, "part"))
  .plain_tables_refuse(
    "a cell's part is not in its form (give the part, or parts=\"none\" in the row's form)",
    names_of[is_unknown & lacks_part]
  )
  .plain_tables_refuse("a cell's part is not in its form", names_of[is_unknown])
  empty <- lapply(places, function(place) {
    key <- place$cells[[1L]]
    lacking <- setdiff(place$form$parts, .plain_tables_pick(place$cells, "part"))
    .plain_tables_name_places(key$panel, key$row, key$column, lacking)
  })
  .plain_tables_refuse("a place in the layout with no cell", unlist(empty))
  .plain_tables_refuse_each(as.character(mapply(.plain_tables_find_misfit, cells, cell_forms)), names_of)
}

# The number columns in which a cell has a value.
.plain_tables_list_given <- function(cell) .plain_tables_numbers[!is.na(unlist(cell[.plain_tables_numbers]))]

# How a cell's numbers differ from those its form prints, in words, or NA. A cell without numbers fits any form.
.plain_tables_find_misfit <- function(cell, form) {
  given <- .plain_tables_list_given(cell)
  if (!length(given)) {
    return(NA_character_)
  }
  if (form$show == "value" && !"value" %in% given) {
    return(paste("a cell with no value has", paste(given, collapse = " and ")))
  }
  used <- c(unlist(.plain_tables_prints[c(form$show, form$beside, form$below)]), if (form$stars) "p_value")
  lacking <- setdiff(.plain_tables_numbers[.plain_tables_numbers %in% used], given)
  if (length(lacking)) {
    lacked <- paste(lacking, collapse = " and ")
    says <- "which its form prints or uses (a row or column without says so in its form)"
    return(paste0("a cell has no ", lacked, ", ", says))
  }
  unused <- setdiff(given, used)
  if (length(unused)) {
    return(paste("a cell's form doesn't print or use its", paste(unused, collapse = " and ")))
  }
  NA_character_
}

# -- the style --------------------------------------------------------------------------------------------------------

#' The paper's table style for write_plain_table(), read through the driver's param() and param_path().
#'
#' Further arguments override a setting for one table by its name without table_: size, row_gap, interval_units, or
#' numbers_folder, a path (an empty text writes no numbers). The settings of the legend and the notes can't be
#' overridden, since both are one command for the whole paper.
#' @export
plain_table_style <- function(param, param_path, ...) {
  overrides <- list(...)
  given <- if (is.null(names(overrides))) rep("", length(overrides)) else names(overrides)
  shared <- given[grepl("^(star|notes)_|^p_leading_zero$", given)]
  if (length(shared)) {
    stop(
      "plain_table_style: ",
      paste(shared, collapse = ", "),
      " can't change for one table: \\starlegend and \\tabnotes are the same under every table of the paper; ",
      "change the setting in analysis/params.yml",
      call. = FALSE
    )
  }
  own <- list()
  for (setting in .plain_tables_settings) {
    field <- sub("^table_", "", setting)
    own[[field]] <- if (field %in% given) {
      overrides[[field]]
    } else if (field == "numbers_folder" && nzchar(param(setting))) {
      param_path(setting) # an empty setting is no folder, where param_path() would give the project's own
    } else {
      param(setting)
    }
    value <- own[[field]]
    is_flag <- field == "interval_units"
    if (!(if (is_flag) isTRUE(value) || isFALSE(value) else .plain_tables_is_text(value, empty = TRUE))) {
      stop("plain_table_style: ", setting, " has to be ", if (is_flag) "true or false" else "text", call. = FALSE)
    }
  }
  if (!grepl("^[A-Za-z]*$", own$below_size)) {
    stop("plain_table_style: table_below_size has to be a size name without the backslash", call. = FALSE)
  }
  writer <- do.call(table_style, c(list(param), overrides[!given %in% names(own)]))
  structure(c(list(writer = writer), own), class = "plain_tables_style")
}

# -- the files --------------------------------------------------------------------------------------------------------

#' Write a table: its LaTeX, its numbers and the paper's table commands.
#'
#' The LaTeX is written at path. The numbers are written in the style's numbers folder under the same name, as CSV.
#' table_commands.tex, with the commands tabnotes and starlegend, is written beside the table. table: what plain_table()
#' returns. style: what plain_table_style() returns. made_by: the script the table's first line names, by default the
#' one that is running. Another file under the name of the numbers or of the commands is never replaced: the error names
#' it, and no file is written. Returns the path.
#' @export
write_plain_table <- function(table, path, style, made_by = NULL) {
  if (!inherits(table, "plain_tables_table")) {
    stop("write_plain_table: table has to be what plain_table() returns", call. = FALSE)
  }
  if (!inherits(style, "plain_tables_style")) {
    stop("write_plain_table: style has to be what plain_table_style() returns", call. = FALSE)
  }
  if (basename(path) == .plain_tables_commands_file) {
    taken <- " is the name of the file with \\tabnotes and \\starlegend; give the table another name"
    stop("write_plain_table: ", .plain_tables_commands_file, taken, call. = FALSE)
  }
  numbers <- if (nzchar(style$numbers_folder)) {
    file.path(style$numbers_folder, paste0(sub("[.][^.]*$", "", basename(path)), ".csv"))
  }
  if (!is.null(numbers)) {
    first_line <- paste(.plain_tables_columns, collapse = ",")
    .plain_tables_refuse_other_file(numbers, first_line, "a table's plain numbers")
  }
  commands <- file.path(dirname(path), .plain_tables_commands_file)
  what <- "the file with \\tabnotes and \\starlegend"
  .plain_tables_refuse_other_file(commands, .plain_tables_commands_first_line, what)
  write_tex(.plain_tables_format_table(table, style), path, made_by = made_by)
  if (!is.null(numbers)) {
    .plain_tables_write_text(.plain_tables_format_numbers(table$cells), numbers)
  }
  text <- .plain_tables_format_commands(style$writer)
  # Unchanged, the file is left alone: other scripts and LaTeX may be reading it.
  if (!file.exists(commands) || !identical(readBin(commands, "raw", file.size(commands)), charToRaw(text))) {
    .plain_tables_write_text(text, commands)
  }
  invisible(path)
}

# Stops when the file at `path` isn't `what`, a file of write_plain_table(), whose first line is `first_line`. An empty
# file may be replaced.
.plain_tables_refuse_other_file <- function(path, first_line, what) {
  found <- if (file.exists(path)) readLines(path, n = 1L, warn = FALSE)
  if (length(found) && !identical(found, first_line)) {
    remedy <- "; move or rename it, then run the script again"
    stop("write_plain_table: ", path, " is another file, not ", what, remedy, call. = FALSE)
  }
}

# Writes a file whole (UTF-8, LF line ends) under another name, then renames it, so no reader sees half of it.
.plain_tables_write_text <- function(text, path) {
  dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
  partial <- tempfile(paste0(".", basename(path), "."), tmpdir = dirname(path))
  on.exit(unlink(partial))
  writeBin(charToRaw(enc2utf8(text)), partial)
  if (!file.rename(partial, path)) {
    stop("write_plain_table: can't write ", path, call. = FALSE)
  }
}

# The plain table as CSV text: 15 significant digits, a missing value as an empty field, and quotes only around a field
# that has a comma, a quote or a line break.
.plain_tables_format_numbers <- function(cells) {
  fields <- lapply(cells, function(values) {
    text <- if (is.numeric(values)) sprintf("%.15g", values) else values
    text[is.na(values)] <- ""
    quoted <- grepl("[\",\r\n]", text)
    text[quoted] <- paste0("\"", gsub("\"", "\"\"", text[quoted], fixed = TRUE), "\"")
    text
  })
  rows <- c(paste(names(cells), collapse = ","), do.call(paste, c(unname(fields), sep = ",")))
  paste0(rows, "\n", collapse = "")
}

# The text of table_commands.tex, from the writer's style.
.plain_tables_format_commands <- function(writer) {
  size <- if (nzchar(writer$notes_size)) paste0("\\", writer$notes_size, " ") else ""
  lead <- if (nzchar(writer$notes_lead)) paste0(writer$notes_lead, " ") else ""
  enc2utf8(paste0(
    .plain_tables_commands_first_line,
    "\n\\newcommand{\\tabnotes}[1]{\\par\\vspace{",
    writer$notes_skip,
    "}\\begin{minipage}{",
    writer$notes_width,
    "}",
    size,
    lead,
    "#1\\end{minipage}}\n",
    "\\newcommand{\\starlegend}{",
    star_legend(writer),
    "}\n"
  ))
}

# -- the table's LaTeX ------------------------------------------------------------------------------------------------

# The table's file after its first line: the star rule as a comment when a cell can have a star, then the tabular.
.plain_tables_format_table <- function(table, style) {
  count <- length(table$column_types) - 1L
  rows <- if (!is.null(table$headings)) {
    .plain_tables_format_headings(table$headings, table$stub, table$column_types)
  }
  for (panel in table$panels) {
    rows <- c(rows, .plain_tables_rules[[panel$above]])
    if (length(panel$title)) {
      title <- .plain_tables_set_font(panel$title, .plain_tables_fill(panel$font, "italic"))
      rows <- c(rows, table_row(paste0("\\multicolumn{", count + 1L, "}{l}{", title, "}")))
    }
    if (panel$own) {
      rows <- c(rows, .plain_tables_format_headings(panel$headings, panel$stub, table$column_types))
    }
    for (row in panel$rows) {
      above <- .plain_tables_rules[[.plain_tables_fill(row$above, "none")]]
      rows <- c(rows, above, .plain_tables_format_row(row, count, style))
    }
  }
  # The legend is in the manuscript's notes, so the writer gets a style without stars and adds none.
  without_stars <- style$writer
  without_stars$star_thresholds <- numeric()
  without_stars$star_markers <- character()
  text <- tex_table(paste(table$column_types, collapse = ""), .plain_tables_shield_start(rows), without_stars)
  # Also when no p-value is low enough for a star today: under another rule, the table could have one.
  can_have_stars <- vapply(
    .plain_tables_gather_places(table$panels),
    function(place) place$form$stars && any(!is.na(vapply(place$cells, `[[`, 0, "p_value"))),
    NA
  )
  paste0(if (any(can_have_stars)) .plain_tables_describe_stars(style$writer), text)
}

# The star rule as a comment line, from the legend: % Stars: * p<0.10, ** p<0.05, or % Stars: none.
.plain_tables_describe_stars <- function(writer) {
  legend <- sub("[.]$", "", star_legend(writer))
  legend <- gsub("}p", " p", gsub("$^{", "", legend, fixed = TRUE), fixed = TRUE)
  legend <- gsub("$", "", legend, fixed = TRUE)
  paste0("% Stars: ", if (nzchar(legend)) legend else "none", "\n")
}

# Lines of a table or of a heading, with a [ or * at the start in braces: LaTeX would read either as an argument of the
# line end or the rule before it.
.plain_tables_shield_start <- function(lines) sub("^(\\s*)([[*])", "\\1{\\2}", lines, perl = TRUE)

# Text in "italic" or "bold", or as it is for "none" or no font; an empty text stays empty.
.plain_tables_set_font <- function(text, font) {
  command <- switch(.plain_tables_fill(font, "none"), italic = "\\textit{", bold = "\\textbf{")
  if (is.null(command)) text else ifelse(nzchar(text), paste0(command, text, "}"), "")
}

# A heading's lines above each other, aligned at the bottom: a small tabular of one column.
.plain_tables_stack_lines <- function(lines, align) {
  if (length(lines) < 2L) {
    return(paste(lines, collapse = ""))
  }
  stacked <- paste(.plain_tables_shield_start(lines), collapse = "\\\\")
  paste0("\\begin{tabular}[b]{@{}", align, "@{}}", stacked, "\\end{tabular}")
}

# The table lines of one set of headings and the rule under them; a line without a heading is left out, and without any
# heading the rule is too.
.plain_tables_format_headings <- function(headings, stub, column_types) {
  count <- length(column_types) - 1L
  rows <- character()
  lines <- vapply(headings$bands, `[[`, 0L, "line")
  for (line in sort(unique(lines), decreasing = TRUE)) {
    groups <- lapply(headings$bands[lines == line], function(band) {
      list(label = .plain_tables_stack_lines(band$label, "c"), first = band$first, last = band$last)
    })
    rows <- c(rows, header_band(groups, seq_len(count)))
  }
  aligned <- ifelse(startsWith(column_types, "p"), "l", column_types)[-1L]
  cells <- .plain_tables_stack_lines(stub, "l")
  for (k in seq_along(headings$columns)) {
    cells <- c(cells, .plain_tables_stack_lines(headings$columns[[k]]$label, aligned[[k]]))
  }
  if (any(nzchar(cells))) {
    rows <- c(rows, table_row(c(cells, rep("", count + 1L - length(cells)))))
  }
  if (length(rows)) c(rows, "\\midrule") else rows
}

# The table lines of a row: its numbers, the line under them, then the further lines of its label. A line after the
# first is left out when it is empty.
.plain_tables_format_row <- function(row, count, style) {
  label <- .plain_tables_set_font(row$label, row$font)
  label <- paste0(ifelse(isTRUE(row$indent) & nzchar(label), "\\quad ", rep("", length(label))), label)
  label <- c(label, rep("", max(0L, 2L - length(label))))
  printed <- lapply(row$places, .plain_tables_format_place, style = style)
  numbers_line <- .plain_tables_set_font(vapply(printed, `[[`, "", 1L), row$font)
  line_under <- .plain_tables_set_font(vapply(printed, `[[`, "", 2L), row$font)
  if (nzchar(style$below_size)) {
    line_under <- ifelse(nzchar(line_under), paste0("{\\", style$below_size, " ", line_under, "}"), "")
  }
  rows <- .plain_tables_join_line(label[[1L]], row$places, numbers_line, count)
  if (any(nzchar(c(label[[2L]], line_under)))) {
    rows <- c(rows, .plain_tables_join_line(label[[2L]], row$places, line_under, count))
  }
  for (line in label[-(1:2)]) {
    rows <- c(rows, if (nzchar(line)) .plain_tables_join_line(line, list(), character(), count))
  }
  if (length(rows) > 1L && nzchar(style$row_gap)) {
    rows[[length(rows)]] <- paste0(rows[[length(rows)]], "[", style$row_gap, "]")
  }
  rows
}

# One table line: the label, then each place's text at its column, across a group's columns for a spanning cell; the
# other columns are empty.
.plain_tables_join_line <- function(label, places, texts, count) {
  cells <- rep("", count)
  dropped <- integer()
  for (k in which(nzchar(texts))) {
    place <- places[[k]]
    text <- texts[[k]]
    if (place$is_group) {
      text <- paste0("\\multicolumn{", place$count, "}{c}{", text, "}")
      dropped <- c(dropped, place$first + seq_len(place$count - 1L))
    }
    cells[[place$first]] <- text
  }
  table_row(c(label, cells[!seq_len(count) %in% dropped]))
}

# What a place prints, as (in its cell, on the line under it), its parts joined.
.plain_tables_format_place <- function(place, style) {
  printed <- lapply(place$cells, .plain_tables_format_cell, form = place$form, style = style)
  join <- if (is.null(place$form$join)) "" else .plain_tables_joins[[place$form$join]]
  c(paste(vapply(printed, `[[`, "", 1L), collapse = join), printed[[1L]][[2L]])
}

# What one cell prints, as (in the cell, on the line under it). A cell without a number or a text isn't available and
# prints the style's missing marker.
.plain_tables_format_cell <- function(cell, form, style) {
  if (!is.na(cell$tex)) {
    return(c(cell$tex, ""))
  }
  if (!is.na(cell$text)) {
    return(c(tex_text(cell$text), ""))
  }
  if (!length(.plain_tables_list_given(cell))) {
    return(c(tex_number(NA_real_, style$writer), ""))
  }
  printed <- .plain_tables_format_number(cell, form$show, form, style)
  if (form$stars) {
    printed <- paste0(printed, star_marker(cell$p_value, style$writer))
  }
  beside <- .plain_tables_format_extra(cell, form$beside, form, style)
  c(paste0(printed, if (nzchar(beside)) " ", beside), .plain_tables_format_extra(cell, form$below, form, style))
}

# What is beside or below a value: its SE, interval or p-value, the p-value in the SE's brackets.
.plain_tables_format_extra <- function(cell, what, form, style) {
  text <- .plain_tables_format_number(cell, what, form, style)
  brackets <- style$writer$se_brackets
  if (what == "p") paste0(brackets[[1L]], text, brackets[[2L]]) else text
}

# A cell's "value", "se", "interval" or "p" as LaTeX, the SE in its brackets; empty for "none".
.plain_tables_format_number <- function(cell, what, form, style) {
  writer <- style$writer
  prefix <- tex_text(form$prefix)
  suffix <- tex_text(form$suffix)
  switch(
    what,
    none = "",
    p = p_cell(cell$p_value, writer),
    interval = .plain_tables_format_interval(cell, form$decimals, style, prefix, suffix),
    value = tex_number(cell$value, writer, form$decimals, form$plus, prefix, suffix),
    se = paste0(
      writer$se_brackets[[1L]],
      tex_number(cell$std_error, writer, form$decimals, prefix = prefix, suffix = suffix),
      writer$se_brackets[[2L]]
    )
  )
}

# A cell's interval as LaTeX, the unit on its bounds when table_interval_units is true. Only then are prefix and suffix
# passed, since a project's table writer may be from before interval_cell() took them.
.plain_tables_format_interval <- function(cell, decimals, style, prefix, suffix) {
  low <- cell$interval_low
  high <- cell$interval_high
  if (!style$interval_units || !nzchar(paste0(prefix, suffix))) {
    return(interval_cell(low, high, style$writer, decimals = decimals))
  }
  if (!all(c("prefix", "suffix") %in% names(formals(interval_cell)))) {
    stop(
      "write_plain_table: interval_cell() in the project's table writer takes no prefix and suffix, which ",
      "table_interval_units needs to print a unit on an interval's bounds; copy interval_cell() into it from ",
      "research-kit's templates/tables/tex_tables.R",
      call. = FALSE
    )
  }
  interval_cell(low, high, style$writer, decimals = decimals, prefix = prefix, suffix = suffix)
}
