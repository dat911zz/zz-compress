/* Reversible domain pre-filters, and their inverses, at a speed that makes the
 * decoder-side cost meaningful.
 *
 * A filter is only interesting here if (gain in ratio) survives (cost of the
 * inverse). The inverse runs on the decode path, so a filter that adds 20% to
 * the ratio but only sustains 800 MB/s has *lowered* the end-to-end throughput
 * below the 1 GB/s target. Implementing these in C rather than Python is what
 * makes that trade-off measurable instead of hypothetical.
 *
 * Everything reads stdin and writes stdout; every forward filter has an exact
 * inverse, checked by SHA-256 in bench/preprocess.sh.
 *
 * build: gcc -O3 -march=native -o bench/filters bench/filters.c
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>

static unsigned char *slurp(size_t *len) {
    size_t cap = 1u << 24, n = 0;
    unsigned char *b = malloc(cap);
    if (!b) { perror("malloc"); exit(1); }
    for (;;) {
        if (n == cap) { cap *= 2; b = realloc(b, cap); if (!b) { perror("realloc"); exit(1); } }
        ssize_t r = read(0, b + n, cap - n);
        if (r < 0) { perror("read"); exit(1); }
        if (r == 0) break;
        n += (size_t)r;
    }
    *len = n;
    return b;
}

static void emit(const void *p, size_t n) {
    const unsigned char *b = p;
    while (n) {
        ssize_t w = write(1, b, n > (1u << 24) ? (1u << 24) : n);
        if (w <= 0) { perror("write"); exit(1); }
        b += w; n -= (size_t)w;
    }
}

/* ---- byte shuffle: group byte i of every record together (Blosc-style) ----
 * For arrays of fixed-width numbers whose high bytes barely change, this turns
 * a high-entropy interleaving into several low-entropy runs. The tail that does
 * not fill a whole record is copied through verbatim so the transform stays
 * exact for any length. */
static void shuffle(unsigned char *in, size_t n, int w, int inverse) {
    size_t recs = n / (size_t)w, tail = n % (size_t)w;
    unsigned char *out = malloc(n);
    if (!out) { perror("malloc"); exit(1); }
    for (int b = 0; b < w; b++) {
        unsigned char *dst = out + (size_t)b * recs;
        if (!inverse)
            for (size_t i = 0; i < recs; i++) dst[i] = in[i * (size_t)w + b];
        else
            for (size_t i = 0; i < recs; i++) out[i * (size_t)w + b] = in[(size_t)b * recs + i];
    }
    if (tail) memcpy(out + recs * (size_t)w, in + recs * (size_t)w, tail);
    emit(out, n);
    free(out);
}

/* ---- delta / xor between consecutive fixed-width records -------------------
 * Applied per byte lane, so it composes with shuffle and needs no endianness
 * assumption. Delta suits smoothly varying integers, xor suits floats whose
 * exponent and high mantissa bits repeat. */
static void lagop(unsigned char *in, size_t n, int w, int inverse, int isxor) {
    size_t recs = n / (size_t)w;
    unsigned char *out = malloc(n);
    if (!out) { perror("malloc"); exit(1); }
    memcpy(out, in, n);
    if (!inverse) {
        for (size_t i = recs; i-- > 1; )
            for (int b = 0; b < w; b++) {
                size_t j = i * (size_t)w + b, k = (i - 1) * (size_t)w + b;
                out[j] = isxor ? (unsigned char)(in[j] ^ in[k])
                               : (unsigned char)(in[j] - in[k]);
            }
    } else {
        for (size_t i = 1; i < recs; i++)
            for (int b = 0; b < w; b++) {
                size_t j = i * (size_t)w + b, k = (i - 1) * (size_t)w + b;
                out[j] = isxor ? (unsigned char)(out[j] ^ out[k])
                               : (unsigned char)(out[j] + out[k]);
            }
    }
    emit(out, n);
    free(out);
}

/* ---- CSV column-major transform -------------------------------------------
 * Rewrites a separator-delimited text table so that all values of column 0 come
 * first, then column 1, and so on. Values within a column are far more similar
 * to each other than to their row neighbours, which is what the match finder
 * wants. Rows whose field count differs from the declared one are passed
 * through in a verbatim escape section, so the transform is exact on real,
 * ragged files rather than only on clean ones.
 *
 * Layout: "ZZC1" | u32 ncols | u32 nrows | u64 raw_tail_len
 *         | per column: values separated by '\n'
 *         | verbatim tail (rows that did not match ncols, and any final partial line)
 */
static void csvsplit(unsigned char *in, size_t n, int ncols, char sep) {
    /* First pass: find the longest prefix of complete, well-formed rows. */
    size_t pos = 0, nrows = 0, good_end = 0;
    for (;;) {
        unsigned char *nl = memchr(in + pos, '\n', n - pos);
        if (!nl) break;
        size_t len = (size_t)(nl - (in + pos));
        int fields = 1;
        for (size_t i = 0; i < len; i++) if (in[pos + i] == (unsigned char)sep) fields++;
        if (fields != ncols) break;
        pos = (size_t)(nl - in) + 1;
        good_end = pos; nrows++;
    }
    /* Second pass: emit column by column. */
    size_t cap = n + 64, outn = 0;
    unsigned char *out = malloc(cap);
    if (!out) { perror("malloc"); exit(1); }
    memcpy(out, "ZZC1", 4); outn = 4;
    uint32_t c32 = (uint32_t)ncols, r32 = (uint32_t)nrows;
    uint64_t tail = (uint64_t)(n - good_end);
    memcpy(out + outn, &c32, 4); outn += 4;
    memcpy(out + outn, &r32, 4); outn += 4;
    memcpy(out + outn, &tail, 8); outn += 8;
    for (int c = 0; c < ncols; c++) {
        size_t p = 0;
        for (size_t r = 0; r < nrows; r++) {
            unsigned char *nl = memchr(in + p, '\n', good_end - p);
            size_t len = (size_t)(nl - (in + p));
            size_t s = 0, e = len;
            int cur = 0;
            for (size_t i = 0; i <= len; i++) {
                if (i == len || in[p + i] == (unsigned char)sep) {
                    if (cur == c) { e = i; break; }
                    cur++; s = i + 1;
                }
            }
            memcpy(out + outn, in + p + s, e - s); outn += e - s;
            out[outn++] = '\n';
            p = (size_t)(nl - in) + 1;
        }
    }
    memcpy(out + outn, in + good_end, n - good_end); outn += n - good_end;
    emit(out, outn);
    free(out);
}

static void csvjoin(unsigned char *in, size_t n, char sep) {
    if (n < 20 || memcmp(in, "ZZC1", 4)) { fprintf(stderr, "csvjoin: bad header\n"); exit(1); }
    uint32_t ncols, nrows; uint64_t tail;
    memcpy(&ncols, in + 4, 4); memcpy(&nrows, in + 8, 4); memcpy(&tail, in + 12, 8);
    unsigned char *body = in + 20;
    size_t bodyn = n - 20 - (size_t)tail;

    /* Index every column's row offsets in one linear scan. */
    unsigned char **start = malloc(sizeof(*start) * (size_t)ncols * nrows);
    uint32_t *flen = malloc(sizeof(*flen) * (size_t)ncols * nrows);
    if (!start || !flen) { perror("malloc"); exit(1); }
    size_t p = 0;
    for (uint32_t c = 0; c < ncols; c++)
        for (uint32_t r = 0; r < nrows; r++) {
            unsigned char *nl = memchr(body + p, '\n', bodyn - p);
            if (!nl) { fprintf(stderr, "csvjoin: truncated\n"); exit(1); }
            start[(size_t)c * nrows + r] = body + p;
            flen[(size_t)c * nrows + r] = (uint32_t)(nl - (body + p));
            p = (size_t)(nl - body) + 1;
        }
    size_t cap = n + 16, outn = 0;
    unsigned char *out = malloc(cap);
    if (!out) { perror("malloc"); exit(1); }
    for (uint32_t r = 0; r < nrows; r++) {
        for (uint32_t c = 0; c < ncols; c++) {
            uint32_t L = flen[(size_t)c * nrows + r];
            memcpy(out + outn, start[(size_t)c * nrows + r], L); outn += L;
            out[outn++] = (c + 1 == ncols) ? '\n' : (unsigned char)sep;
        }
    }
    memcpy(out + outn, body + bodyn, (size_t)tail); outn += (size_t)tail;
    emit(out, outn);
    free(out); free(start); free(flen);
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr,
            "usage: filters <op> [args]\n"
            "  shuffle N | unshuffle N        byte-lane transpose of N-byte records\n"
            "  delta N   | undelta N          per-lane delta against the previous record\n"
            "  xor N     | unxor N            per-lane xor against the previous record\n"
            "  csvsplit NCOLS [SEP] | csvjoin [SEP]   column-major rewrite of a text table\n");
        return 2;
    }
    size_t n; unsigned char *in = slurp(&n);
    const char *op = argv[1];
    int w = argc > 2 ? atoi(argv[2]) : 4;
    char sep = ';';
    if (!strcmp(op, "shuffle"))        shuffle(in, n, w, 0);
    else if (!strcmp(op, "unshuffle")) shuffle(in, n, w, 1);
    else if (!strcmp(op, "delta"))     lagop(in, n, w, 0, 0);
    else if (!strcmp(op, "undelta"))   lagop(in, n, w, 1, 0);
    else if (!strcmp(op, "xor"))       lagop(in, n, w, 0, 1);
    else if (!strcmp(op, "unxor"))     lagop(in, n, w, 1, 1);
    else if (!strcmp(op, "csvsplit")) { if (argc > 3) sep = argv[3][0]; csvsplit(in, n, w, sep); }
    else if (!strcmp(op, "csvjoin"))  { if (argc > 2) sep = argv[2][0]; csvjoin(in, n, sep); }
    else { fprintf(stderr, "unknown op %s\n", op); return 2; }
    return 0;
}
