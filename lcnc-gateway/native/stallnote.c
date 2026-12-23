/* stallnote — the gateway's notes for the stall observer (M9 part 1).
 *
 * The two threads that must never wait (the event loop with its heartbeat, the
 * one command thread) leave a 64-byte record in their own ring: no system
 * call, no allocation, no lock, no Python object. A native thread that never
 * takes the GIL carries the rings into a named pipe, and every 50 ms a STAND:
 * what each producer did last, read beside the ring — so a begin is known as
 * open even when its record was lost, and even while the binding holds the GIL.
 *
 * Nothing in the control path depends on it: every failure is a lost, counted
 * record. Loaded with ctypes.PyDLL (notes) and ctypes.CDLL (start).
 *
 * One producer per ring: the first thread that notes owns it; a note from
 * another thread is refused and counted (`foreign`), never written.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define MAGIC 0x4e4c5453u /* "STLN" */
#define RING 256u         /* records per producer (a power of two) */
#define BATCH 64u         /* records per write: 4096 bytes = PIPE_BUF, never torn */
#define ROUND_NS 5000000ull
#define STAND_NS 50000000ull
#define SNAP_TRIES 3

/* The order of every snapshot access (plan v7, MT716-01): all in one total
 * order, so an accepted snapshot is ONE generation. Only the counter-test
 * builds it weaker. */
#ifndef SNAP_ORDER
#define SNAP_ORDER memory_order_seq_cst
#endif

enum { T_BEAT = 1, T_BEGIN = 2, T_END = 3, T_STAND = 4 };
enum { P_LOOP = 0, P_WRITE = 1, PRODUCERS = 2 };
enum { STAND_PARTS = 8 };

typedef struct {
    uint32_t magic;
    uint8_t type, code, part, parts;
    uint64_t seq; /* the producer's own number; a stand's number */
    uint64_t t_ns;
    uint64_t w[4];
    uint32_t aux;
    uint32_t crc; /* of the 60 bytes before it; the sender fills it */
} rec_t;
_Static_assert(sizeof(rec_t) == 64, "a record is 64 bytes");
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2 && ATOMIC_LONG_LOCK_FREE == 2 && ATOMIC_INT_LOCK_FREE == 2,
               "the notes must be lock-free");

/* What a producer did last. One version over all fields of the producer. */
enum {
    F_SEQ,                          /* records produced (kept or lost) */
    F_STATE, F_T, F_PID, F_TICKS,   /* the loop: its last beat */
    F_KIND0, F_KIND1, F_CALL, F_BEGIN_T,          /* the writer: its last begin… */
    F_END_CALL, F_OUTCOME, F_END_T, F_END_DUR, F_ENDS, /* …and its last end */
    F_REFUSED, F_END_KEPT,          /* ends the full ring refused; the last one is in the ring */
    FIELDS
};

typedef struct {
    /* written by the producer */
    _Alignas(64) _Atomic uint64_t head;
    _Atomic uint64_t lost_ring;
    _Atomic uint64_t version;
    _Atomic uint64_t f[FIELDS];
    uint64_t seq, call, ends, refused, begin_t; /* the producer's own, never shared */
    int open;
    /* written once by the first caller, then only read */
    _Atomic uintptr_t owner;
    _Atomic uint64_t foreign;
    /* written by the sender */
    _Alignas(64) _Atomic uint64_t tail;
    uint64_t done, done_ends, lost_pipe;
    _Alignas(64) rec_t ring[RING];
} producer_t;

typedef struct {
    producer_t p[PRODUCERS];
} shared_t;

/* The producers read this pointer and nothing else global: unset = no-op. */
static _Atomic(shared_t *) g_sh;
static atomic_int g_started;
static int g_fd = -1;

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts); /* the vDSO: no system call */
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

/* ── the producers ─────────────────────────────────────────────────────── */

static int owns(producer_t *p) {
    uintptr_t me = (uintptr_t)pthread_self();
    uintptr_t have = atomic_load_explicit(&p->owner, memory_order_relaxed);
    if (have == me) return 1;
    if (have == 0 && atomic_compare_exchange_strong(&p->owner, &have, me)) return 1;
    atomic_fetch_add_explicit(&p->foreign, 1, memory_order_relaxed);
    return 0;
}

static void snap_open(producer_t *p) {
    uint64_t v = atomic_load_explicit(&p->version, memory_order_relaxed); /* its only writer */
    atomic_store_explicit(&p->version, v + 1, SNAP_ORDER);
}

static void snap_close(producer_t *p) {
    uint64_t v = atomic_load_explicit(&p->version, memory_order_relaxed);
    atomic_store_explicit(&p->version, v + 1, SNAP_ORDER);
}

static void snap_set(producer_t *p, int field, uint64_t value) {
    atomic_store_explicit(&p->f[field], value, SNAP_ORDER);
}

/* Room for one more? Asked once per note, before its snapshot, so the snapshot
 * says what becomes of the record (only this thread fills the ring: room stays). */
static int room(producer_t *p) {
    return atomic_load_explicit(&p->head, memory_order_relaxed)
           - atomic_load_explicit(&p->tail, memory_order_acquire) < RING;
}

/* The record into the ring; no room = lost and counted, never waited for. */
static void push(producer_t *p, int keep, uint8_t type, uint8_t code, uint64_t seq, uint64_t t,
                 uint64_t w0, uint64_t w1, uint64_t w2, uint64_t w3) {
    uint64_t head = atomic_load_explicit(&p->head, memory_order_relaxed);
    if (!keep) {
        atomic_fetch_add_explicit(&p->lost_ring, 1, memory_order_relaxed);
        return;
    }
    rec_t *r = &p->ring[head % RING];
    r->magic = MAGIC;
    r->type = type;
    r->code = code;
    r->part = 0;
    r->parts = 1;
    r->seq = seq;
    r->t_ns = t;
    r->w[0] = w0;
    r->w[1] = w1;
    r->w[2] = w2;
    r->w[3] = w3;
    r->aux = 0;
    atomic_store_explicit(&p->head, head + 1, memory_order_release);
}

static void put_beat(producer_t *p, uint64_t t, uint64_t state, uint64_t pid, uint64_t ticks) {
    uint64_t seq = ++p->seq;
    snap_open(p);
    snap_set(p, F_SEQ, seq);
    snap_set(p, F_STATE, state);
    snap_set(p, F_T, t);
    snap_set(p, F_PID, pid);
    snap_set(p, F_TICKS, ticks);
    snap_close(p);
    push(p, room(p), T_BEAT, (uint8_t)state, seq, t, pid, ticks, 0, 0);
}

static void put_begin(producer_t *p, uint64_t t, uint64_t k0, uint64_t k1) {
    uint64_t seq = ++p->seq, call = ++p->call;
    p->begin_t = t;
    p->open = 1;
    snap_open(p);
    snap_set(p, F_SEQ, seq);
    snap_set(p, F_KIND0, k0);
    snap_set(p, F_KIND1, k1);
    snap_set(p, F_CALL, call);
    snap_set(p, F_BEGIN_T, t);
    snap_close(p);
    push(p, room(p), T_BEGIN, 0, seq, t, k0, k1, call, 0);
}

static void put_end(producer_t *p, uint64_t t, uint64_t outcome, uint64_t dur) {
    if (!p->open) return; /* an end without a begin says nothing */
    p->open = 0;
    uint64_t seq = ++p->seq, ends = ++p->ends;
    int keep = room(p);
    if (!keep) p->refused++;
    snap_open(p);
    snap_set(p, F_SEQ, seq);
    snap_set(p, F_END_CALL, p->call);
    snap_set(p, F_OUTCOME, outcome);
    snap_set(p, F_END_T, t);
    snap_set(p, F_END_DUR, dur);
    snap_set(p, F_ENDS, ends);
    snap_set(p, F_REFUSED, p->refused);
    snap_set(p, F_END_KEPT, (uint64_t)keep);
    snap_close(p);
    push(p, keep, T_END, (uint8_t)outcome, seq, t, dur, 0, p->call, ends);
}

/* The event loop, every heartbeat tick: 1 = beating, 0 = wanted silent; the
 * linuxcncsvr this gateway is bound to (0, 0 = none). */
void stallnote_beat(int state, uint32_t pid, uint64_t ticks) {
    shared_t *s = atomic_load_explicit(&g_sh, memory_order_acquire);
    if (!s || !owns(&s->p[P_LOOP])) return;
    put_beat(&s->p[P_LOOP], now_ns(), state != 0, pid, ticks);
}

/* The command thread, right before the binding: the command's KIND (its
 * method's name, 16 bytes at most), never its text. */
void stallnote_begin(const char *kind) {
    shared_t *s = atomic_load_explicit(&g_sh, memory_order_acquire);
    if (!s || !owns(&s->p[P_WRITE])) return;
    union { char c[16]; uint64_t w[2]; } k = {{0}};
    for (unsigned i = 0; kind && i < sizeof k.c && kind[i]; i++) k.c[i] = kind[i];
    put_begin(&s->p[P_WRITE], now_ns(), k.w[0], k.w[1]);
}

/* …and right after it: 0 = returned, 1 = not sent, 2 = raised. */
void stallnote_end(int outcome) {
    shared_t *s = atomic_load_explicit(&g_sh, memory_order_acquire);
    if (!s || !owns(&s->p[P_WRITE])) return;
    uint64_t t = now_ns();
    put_end(&s->p[P_WRITE], t, (uint64_t)outcome, t - s->p[P_WRITE].begin_t);
}

/* ── the sender ────────────────────────────────────────────────────────── */

static uint32_t g_crc[256];

static void crc_init(void) {
    for (uint32_t i = 0; i < 256; i++) {
        uint32_t c = i;
        for (int k = 0; k < 8; k++) c = c & 1 ? 0xedb88320u ^ (c >> 1) : c >> 1;
        g_crc[i] = c;
    }
}

static uint32_t crc32_of(const void *data, size_t n) { /* zlib's CRC-32 */
    const uint8_t *b = data;
    uint32_t c = 0xffffffffu;
    while (n--) c = g_crc[(c ^ *b++) & 255] ^ (c >> 8);
    return c ^ 0xffffffffu;
}

static void seal(rec_t *r) { r->crc = crc32_of(r, offsetof(rec_t, crc)); }

/* One generation of a producer's fields, or 0: not cleared up in three reads. */
static int snapshot(producer_t *p, uint64_t out[FIELDS]) {
    for (int i = 0; i < SNAP_TRIES; i++) {
        uint64_t copy[FIELDS];
        uint64_t v = atomic_load_explicit(&p->version, SNAP_ORDER);
        for (int k = 0; k < FIELDS; k++) copy[k] = atomic_load_explicit(&p->f[k], SNAP_ORDER);
        if (atomic_load_explicit(&p->version, SNAP_ORDER) == v && !(v & 1)) {
            memcpy(out, copy, sizeof copy);
            return 1;
        }
    }
    memset(out, 0, FIELDS * sizeof out[0]);
    return 0;
}

typedef struct {
    int fd;
    uint64_t stand_no, stands_lost, late_ns, errors;
    int last_errno;
    rec_t batch[BATCH];
} sender_t;

static int put_pipe(sender_t *s, const rec_t *r, size_t n) {
    ssize_t want = (ssize_t)(n * sizeof *r), got = write(s->fd, r, (size_t)want);
    if (got == want) return 1;
    if (got >= 0 || errno != EAGAIN) {
        s->errors++;
        s->last_errno = got >= 0 ? EIO : errno;
    }
    return 0;
}

static void part(rec_t *r, int i, uint64_t no, uint64_t t, int ok,
                 uint64_t a, uint64_t b, uint64_t c, uint64_t d) {
    *r = (rec_t){.magic = MAGIC, .type = T_STAND, .code = (uint8_t)(ok != 0), .part = (uint8_t)i,
                 .parts = STAND_PARTS, .seq = no, .t_ns = t, .w = {a, b, c, d}};
    seal(r);
}

/* The newest state of both producers, in one write. `code` 0 on a producer's
 * part = this part is not cleared up (its producer stands inside its note). */
static int send_stand(sender_t *s, shared_t *sh) {
    uint64_t l[FIELDS], w[FIELDS], t = now_ns(), no = ++s->stand_no;
    producer_t *pl = &sh->p[P_LOOP], *pw = &sh->p[P_WRITE];
    int okl = snapshot(pl, l), okw = snapshot(pw, w);
    rec_t r[STAND_PARTS];
    part(&r[0], 0, no, t, 1, s->late_ns, s->stands_lost, s->errors, (uint64_t)s->last_errno);
    part(&r[1], 1, no, t, okl, l[F_SEQ], pl->done, atomic_load(&pl->lost_ring), pl->lost_pipe);
    part(&r[2], 2, no, t, okl, l[F_STATE], l[F_T], l[F_PID], l[F_TICKS]);
    part(&r[3], 3, no, t, okw, w[F_SEQ], pw->done, atomic_load(&pw->lost_ring), pw->lost_pipe);
    part(&r[4], 4, no, t, okw, w[F_KIND0], w[F_KIND1], w[F_CALL], w[F_BEGIN_T]);
    part(&r[5], 5, no, t, okw, w[F_END_CALL], w[F_OUTCOME], w[F_END_T], w[F_END_DUR]);
    part(&r[6], 6, no, t, okw, w[F_ENDS], pw->done_ends, w[F_REFUSED], w[F_END_KEPT]);
    part(&r[7], 7, no, t, 1, atomic_load(&pl->foreign), atomic_load(&pw->foreign), 0, 0);
    if (!put_pipe(s, r, STAND_PARTS)) {
        s->stands_lost++;
        return 0;
    }
    s->late_ns = 0;
    return 1;
}

/* At most one write per ring and round: a full ring never crowds out the
 * other one or the stand. Taken records are sent or counted as lost. */
static void send_ring(sender_t *s, producer_t *p) {
    uint64_t tail = atomic_load_explicit(&p->tail, memory_order_relaxed);
    uint64_t n = atomic_load_explicit(&p->head, memory_order_acquire) - tail;
    if (!n) return;
    if (n > BATCH) n = BATCH;
    for (uint64_t i = 0; i < n; i++) {
        s->batch[i] = p->ring[(tail + i) % RING];
        seal(&s->batch[i]);
    }
    if (!put_pipe(s, s->batch, n)) p->lost_pipe += n;
    for (uint64_t i = 0; i < n; i++)
        if (s->batch[i].type == T_END) p->done_ends++;
    p->done = s->batch[n - 1].seq;
    atomic_store_explicit(&p->tail, tail + n, memory_order_release);
}

/* One round. A due stand goes BEFORE any further record; without room for it
 * the rings keep their records and the next round tries the newest stand. */
static void round_once(sender_t *s, shared_t *sh, uint64_t now, uint64_t *due) {
    if (now >= *due) {
        if (!send_stand(s, sh)) return;
        *due = now + STAND_NS;
    }
    for (int i = 0; i < PRODUCERS; i++) send_ring(s, &sh->p[i]);
}

static sender_t g_sender;

static void *sender_main(void *arg) {
    shared_t *sh = arg;
    uint64_t plan = now_ns(), due = 0;
    for (;;) {
        uint64_t now = now_ns();
        if (now > plan && now - plan > g_sender.late_ns) g_sender.late_ns = now - plan;
        round_once(&g_sender, sh, now, &due);
        plan += ROUND_NS;
        now = now_ns();
        if (plan < now) plan = now + ROUND_NS; /* behind: no burst of rounds */
        struct timespec ts = {(time_t)(plan / 1000000000ull), (long)(plan % 1000000000ull)};
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL);
    }
    return NULL;
}

/* ── the start ─────────────────────────────────────────────────────────── */

/* A forked child has no rings (MADV_DONTFORK keeps the parent's pages its own,
 * so a fork costs the producers no page fault) — its notes are no-ops. */
static void in_child(void) { atomic_store(&g_sh, (shared_t *)0); }

static shared_t *map_rings(int *err) {
    size_t n = sizeof(shared_t);
    void *m = mmap(NULL, n, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) {
        *err = errno;
        return NULL;
    }
    if (madvise(m, n, MADV_DONTFORK) || mlock(m, n)) {
        *err = errno;
        munmap(m, n);
        return NULL;
    }
    memset(m, 0, n); /* touched: no page fault in a note */
    return m;
}

/* 0 = running; -errno = not available (nothing is left behind); -EALREADY =
 * running since an earlier start. `fd` is the pipe's, kept by the library. */
int stallnote_start_fd(int fd) {
    int none = 0, err = 0;
    if (!atomic_compare_exchange_strong(&g_started, &none, 1)) return -EALREADY;
    crc_init();
    shared_t *sh = map_rings(&err);
    if (!sh) {
        atomic_store(&g_started, 0);
        return -err;
    }
    g_fd = g_sender.fd = fd;
    pthread_atfork(NULL, NULL, in_child);
    pthread_attr_t attr;
    pthread_t th;
    sigset_t all, old;
    sigfillset(&all);
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_attr_setstacksize(&attr, 256 * 1024);
    pthread_sigmask(SIG_SETMASK, &all, &old); /* the gateway's signals stay Python's */
    err = pthread_create(&th, &attr, sender_main, sh);
    if (!err) pthread_setname_np(th, "stallnote");
    pthread_sigmask(SIG_SETMASK, &old, NULL);
    pthread_attr_destroy(&attr);
    if (err) {
        munmap(sh, sizeof *sh);
        atomic_store(&g_started, 0);
        return -err;
    }
    atomic_store_explicit(&g_sh, sh, memory_order_release);
    return 0;
}

/* The named pipe, opened for reading too (never read): no reader is no error,
 * and it does not matter who comes first. */
int stallnote_start(const char *path) {
    struct stat st;
    int fd = open(path, O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -errno;
    int rc = fstat(fd, &st) ? -errno : S_ISFIFO(st.st_mode) ? stallnote_start_fd(fd) : -ENOSTR;
    if (rc) close(fd);
    return rc;
}

int stallnote_pipe_bytes(void) { return g_fd < 0 ? -1 : fcntl(g_fd, F_GETPIPE_SZ); }
