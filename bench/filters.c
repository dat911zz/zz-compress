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
#include <time.h>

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
 * exact for any length.
 *
 * Done as a tiled transpose. The naive version walks one byte lane at a time
 * across the whole array, so every lane is a full pass with a stride-w access
 * on one side; on a 100 MiB buffer that misses cache on essentially every
 * access and runs an order of magnitude below memory bandwidth. Tiling keeps
 * both the read and the write side of each tile inside L1, which matters here
 * because this cost lands on the decode path and is being compared against a
 * 1 GB/s target -- a slow implementation would misreport the filter as a loss. */
#define TILE 4096   /* records per tile: TILE*w bytes in, same out, both in L1 */

static size_t shuffle(const unsigned char *in, unsigned char *out, size_t n,
                      int w, int inverse) {
    size_t recs = n / (size_t)w, tail = n % (size_t)w;
    for (size_t t = 0; t < recs; t += TILE) {
        size_t m = recs - t < TILE ? recs - t : TILE;
        for (int b = 0; b < w; b++) {
            if (!inverse) {
                const unsigned char *src = in + t * (size_t)w + b;
                unsigned char *dst = out + (size_t)b * recs + t;
                for (size_t i = 0; i < m; i++) dst[i] = src[i * (size_t)w];
            } else {
                const unsigned char *src = in + (size_t)b * recs + t;
                unsigned char *dst = out + t * (size_t)w + b;
                for (size_t i = 0; i < m; i++) dst[i * (size_t)w] = src[i];
            }
        }
    }
    if (tail) memcpy(out + recs * (size_t)w, in + recs * (size_t)w, tail);
    return n;
}

/* ---- delta / xor against the byte w positions earlier ---------------------
 * Applied per byte lane, so it composes with shuffle and needs no endianness
 * assumption. Delta suits smoothly varying integers, xor suits floats whose
 * exponent and high mantissa bits repeat.
 *
 * Both directions are flat single passes over the buffer. The forward pass has
 * no loop-carried dependency and vectorises; the inverse is a prefix sum with
 * lag w, so it carries a dependency, but at lag w the compiler can still keep w
 * accumulator chains in flight. Writing it as a nested record/lane loop instead
 * -- which is what an index-arithmetic formulation invites -- costs roughly an
 * order of magnitude and would land entirely on the decode side. */
static size_t lagop(const unsigned char *in, unsigned char *out, size_t n,
                    int w, int inverse, int isxor) {
    size_t head = (size_t)w < n ? (size_t)w : n;
    memcpy(out, in, head);
    if (!inverse) {
        if (isxor) for (size_t i = head; i < n; i++) out[i] = (unsigned char)(in[i] ^ in[i - w]);
        else       for (size_t i = head; i < n; i++) out[i] = (unsigned char)(in[i] - in[i - w]);
    } else {
        memcpy(out, in, n);
        if (isxor) for (size_t i = head; i < n; i++) out[i] = (unsigned char)(out[i] ^ out[i - w]);
        else       for (size_t i = head; i < n; i++) out[i] = (unsigned char)(out[i] + out[i - w]);
    }
    return n;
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
static size_t csvsplit(const unsigned char *in, unsigned char *out, size_t n,
                       int ncols, char sep) {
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
    size_t outn = 0;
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
    return outn;
}

static size_t csvjoin(const unsigned char *in, unsigned char *out, size_t n,
                      char sep) {
    if (n < 20 || memcmp(in, "ZZC1", 4)) { fprintf(stderr, "csvjoin: bad header\n"); exit(1); }
    uint32_t ncols, nrows; uint64_t tail;
    memcpy(&ncols, in + 4, 4); memcpy(&nrows, in + 8, 4); memcpy(&tail, in + 12, 8);
    const unsigned char *body = in + 20;
    size_t bodyn = n - 20 - (size_t)tail;

    /* One cursor per column, advanced together while rows are emitted. The
     * obvious alternative -- indexing every field up front -- allocates
     * ncols*nrows entries, which for a few million rows is hundreds of
     * megabytes and is slower than the copy it was meant to accelerate. Two
     * linear passes and ncols pointers do the same job in constant extra
     * space, and this runs on the decode path where that cost is being
     * weighed against a throughput target. */
    const unsigned char **cur = malloc(sizeof(*cur) * (size_t)ncols);
    if (!cur) { perror("malloc"); exit(1); }
    const unsigned char *p = body, *bend = body + bodyn;
    for (uint32_t c = 0; c < ncols; c++) {
        cur[c] = p;
        for (uint32_t r = 0; r < nrows; r++) {
            const unsigned char *nl = memchr(p, '\n', (size_t)(bend - p));
            if (!nl) { fprintf(stderr, "csvjoin: truncated\n"); exit(1); }
            p = nl + 1;
        }
    }

    /* Field reassembly is the whole cost here, and it is on the decode path.
     * Fields in real tables are a handful of bytes, so a byte-at-a-time scan is
     * one branch per byte. Instead: find the newline with a SWAR test over
     * eight bytes at a time and copy a fixed eight bytes, then rewind the write
     * cursor to the field's true length. The over-copy is overwritten by the
     * next field, which is why `out` is allocated with slack; the fast path is
     * only entered while a whole eight-byte read stays inside the input buffer,
     * and the last stretch falls back to the plain loop. */
    const unsigned char *fast_end = (n > 16) ? in + n - 16 : in;
    size_t outn = 0;
    for (uint32_t r = 0; r < nrows; r++) {
        for (uint32_t c = 0; c < ncols; c++) {
            const unsigned char *s = cur[c];
            if (s < fast_end) {
                for (;;) {
                    uint64_t v; memcpy(&v, s, 8);
                    uint64_t m = v ^ 0x0A0A0A0A0A0A0A0AULL;      /* '\n' */
                    uint64_t hit = (m - 0x0101010101010101ULL) & ~m
                                   & 0x8080808080808080ULL;
                    memcpy(out + outn, s, 8);
                    if (hit) {
                        unsigned k = (unsigned)(__builtin_ctzll(hit) >> 3);
                        outn += k; s += k;
                        break;
                    }
                    outn += 8; s += 8;
                    if (s >= fast_end) { while (*s != '\n') out[outn++] = *s++; break; }
                }
            } else {
                while (*s != '\n') out[outn++] = *s++;
            }
            out[outn++] = (c + 1 == ncols) ? '\n' : (unsigned char)sep;
            cur[c] = s + 1;
        }
    }
    memcpy(out + outn, body + bodyn, (size_t)tail); outn += (size_t)tail;
    free(cur);
    return outn;
}

/* op dispatch shared by the stream mode and the in-memory benchmark mode */
static size_t apply(const char *op, const unsigned char *in, unsigned char *out,
                    size_t n, int w, char sep) {
    if (!strcmp(op, "shuffle"))   return shuffle(in, out, n, w, 0);
    if (!strcmp(op, "unshuffle")) return shuffle(in, out, n, w, 1);
    if (!strcmp(op, "delta"))     return lagop(in, out, n, w, 0, 0);
    if (!strcmp(op, "undelta"))   return lagop(in, out, n, w, 1, 0);
    if (!strcmp(op, "xor"))       return lagop(in, out, n, w, 0, 1);
    if (!strcmp(op, "unxor"))     return lagop(in, out, n, w, 1, 1);
    if (!strcmp(op, "csvsplit"))  return csvsplit(in, out, n, w, sep);
    if (!strcmp(op, "csvjoin"))   return csvjoin(in, out, n, sep);
    fprintf(stderr, "unknown op %s\n", op); exit(2);
}

static double now_s(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

static int cmp_d(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return x < y ? -1 : x > y ? 1 : 0;
}

/* In-memory timing. A decoder applies the inverse filter to a buffer it already
 * holds; timing the stream mode instead would fold in two syscall-driven copies,
 * which on this machine cap a plain `cat` at about 1.1 GB/s -- below the very
 * throughput target the filter is being judged against. Reporting that number
 * would blame the filter for the harness. */
static void bench_mode(const char *op, const char *path, int w, char sep, int reps) {
    FILE *fh = fopen(path, "rb");
    if (!fh) { perror(path); exit(1); }
    fseek(fh, 0, SEEK_END); size_t n = (size_t)ftell(fh); fseek(fh, 0, SEEK_SET);
    unsigned char *in = malloc(n), *out = malloc(n + 128);
    if (!in || !out) { perror("malloc"); exit(1); }
    if (fread(in, 1, n, fh) != n) { perror("fread"); exit(1); }
    fclose(fh);

    size_t outn = apply(op, in, out, n, w, sep);          /* warm up */
    double *t = malloc(sizeof(double) * (size_t)reps);
    for (int i = 0; i < reps; i++) {
        double a = now_s();
        outn = apply(op, in, out, n, w, sep);
        t[i] = now_s() - a;
    }
    qsort(t, (size_t)reps, sizeof(double), cmp_d);
    double med = t[reps / 2];
    /* MB/s is quoted over the ORIGINAL byte count in both directions, so a
     * forward and an inverse figure are directly comparable */
    printf("%s,%zu,%zu,%.6f,%.1f\n", op, n, outn, med, (double)n / med / 1e6);
    free(in); free(out); free(t);
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr,
            "usage: filters <op> [N] [SEP]            filter stdin to stdout\n"
            "       filters bench <op> <file> [N] [SEP] [REPS]   time in memory\n"
            "\n"
            "  shuffle N | unshuffle N        byte-lane transpose of N-byte records\n"
            "  delta N   | undelta N          delta against the byte N positions back\n"
            "  xor N     | unxor N            xor against the byte N positions back\n"
            "  csvsplit NCOLS [SEP] | csvjoin [SEP]   column-major rewrite of a table\n"
            "\n"
            "bench prints: op,in_bytes,out_bytes,median_seconds,MB_per_s\n");
        return 2;
    }
    if (!strcmp(argv[1], "bench")) {
        if (argc < 4) { fprintf(stderr, "bench needs <op> <file>\n"); return 2; }
        const char *op = argv[2], *path = argv[3];
        int w = argc > 4 ? atoi(argv[4]) : 4;
        char sep = argc > 5 ? argv[5][0] : ';';
        int reps = argc > 6 ? atoi(argv[6]) : 7;
        if (!strcmp(op, "csvjoin") && argc > 4) sep = argv[4][0];
        bench_mode(op, path, w, sep, reps);
        return 0;
    }
    size_t n; unsigned char *in = slurp(&n);
    const char *op = argv[1];
    int w = argc > 2 ? atoi(argv[2]) : 4;
    char sep = ';';
    if (!strcmp(op, "csvsplit") && argc > 3) sep = argv[3][0];
    if (!strcmp(op, "csvjoin")  && argc > 2) sep = argv[2][0];
    unsigned char *out = malloc(n + 128);   /* slack for csvjoin's over-copy */
    if (!out) { perror("malloc"); exit(1); }
    size_t outn = apply(op, in, out, n, w, sep);
    emit(out, outn);
    return 0;
}
