# The page's results, computed without its code. `explainer.py check` compares the two.
# It reads one row of settings per point from the first file and writes one row of results per point to the second.
files <- commandArgs(trailingOnly = TRUE)
points <- read.csv(files[1])
results <- data.frame(area = points$side^2, double = 4 * points$side^2)
write.csv(results, files[2], row.names = FALSE)
