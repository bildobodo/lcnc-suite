/* The C core's own checks (plan v7: cases 4, 11, 12, 16, 18, 20), one mode per
 * run; exit 0 = holds, 1 = a finding, 2 = the check could not run. It includes
 * the library's source: the cases drive single rounds and single fields. */
#include "stallnote.c"

#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/syscall.h>

#define NEED(ok, ...) do { if (!(ok)) { printf("FAIL %s:%d ", __func__, __LINE__); printf(__VA_ARGS__); puts(""); return 1; } } while (0)

/* ── the fixed relations of the race: every field follows from the number ── */
#define BT(q) ((q) * 7)
#define BD(q) ((q) % 1000)

static int beat_ok(const uint64_t f[FIELDS]) {
    uint64_t q = f[F_SEQ];
    return !q || (f[F_T] == BT(q) && f[F_STATE] == q % 2 && f[F_PID] == BD(q) && f[F_TICKS] == q * 3);
}
static int write_ok(const uint64_t f[FIELDS]) { /* begin = 2c-1, its end = 2c */
    uint64_t q = f[F_SEQ], c = (q + 1) / 2, e = q / 2;
    if (q && (f[F_CALL] != c || f[F_BEGIN_T] != BT(2 * c - 1) || f[F_KIND0] != c || f[F_KIND1] != ~c)) return 0;
    if (f[F_END_CALL] != e || f[F_ENDS] != e) return 0;
    return !e || (f[F_END_T] == BT(2 * e) && f[F_END_DUR] == BD(2 * e) && f[F_OUTCOME] == e % 2);
}

static atomic_int stop_make, stop_read;
static atomic_ullong snaps, unclear, torn;

static void pause_some(uint64_t q) { /* bursts and short rests, or no snapshot ever settles */
    for (volatile unsigned i = 0; i < (q % 64 ? q % 97 : 3000); i++) {}
}
static void *make_beats(void *a) {
    producer_t *p = &((shared_t *)a)->p[P_LOOP];
    while (!atomic_load_explicit(&stop_make, memory_order_relaxed)) {
        uint64_t q = p->seq + 1;
        put_beat(p, BT(q), q % 2, BD(q), q * 3);
        pause_some(q);
    }
    return NULL;
}
static void *make_writes(void *a) {
    producer_t *p = &((shared_t *)a)->p[P_WRITE];
    while (!atomic_load_explicit(&stop_make, memory_order_relaxed)) {
        uint64_t c = p->call + 1;
        put_begin(p, BT(2 * c - 1), c, ~c);
        pause_some(c);
        put_end(p, BT(2 * c), c % 2, BD(2 * c));
        pause_some(c * 31);
    }
    return NULL;
}
static void *read_snaps(void *a) { /* the stand's own read, as often as it goes */
    shared_t *sh = a;
    uint64_t f[FIELDS];
    while (!atomic_load_explicit(&stop_make, memory_order_relaxed))
        for (int i = 0; i < PRODUCERS; i++) {
            if (!snapshot(&sh->p[i], f)) { atomic_fetch_add(&unclear, 1); continue; }
            atomic_fetch_add(&snaps, 1);
            if (!(i == P_LOOP ? beat_ok(f) : write_ok(f))) atomic_fetch_add(&torn, 1);
        }
    return NULL;
}

typedef struct { int fd; uint64_t last[2], got[2], stands, bad, last_stand; } reader_t;

static void take(reader_t *r, const rec_t *x) {
    if (x->magic != MAGIC || x->crc != crc32_of(x, offsetof(rec_t, crc))) { r->bad++; return; }
    if (x->type == T_STAND) {
        r->stands += x->part == 0;
        if (x->part == 0 && x->seq <= r->last_stand) r->bad++;
        if (x->part == 0) r->last_stand = x->seq;
        return;
    }
    int i = x->type == T_BEAT ? P_LOOP : P_WRITE;
    uint64_t q = x->seq, c = (q + 1) / 2;
    if (q <= r->last[i] || x->t_ns != BT(q)) r->bad++;
    if (x->type == T_BEAT && (x->code != q % 2 || x->w[0] != BD(q) || x->w[1] != q * 3)) r->bad++;
    if (x->type == T_BEGIN && (q % 2 != 1 || x->w[2] != c || x->w[0] != c || x->w[1] != ~c)) r->bad++;
    if (x->type == T_END && (q % 2 != 0 || x->w[2] != c || x->w[0] != BD(q) || x->code != c % 2)) r->bad++;
    r->last[i] = q;
    r->got[i]++;
}
static void *read_pipe(void *a) {
    reader_t *r = a;
    static rec_t buf[512];
    for (;;) {
        int last = atomic_load(&stop_read);
        ssize_t n = read(r->fd, buf, sizeof buf);
        if (n > 0 && n % (ssize_t)sizeof buf[0]) r->bad++;
        for (ssize_t i = 0; i < n / (ssize_t)sizeof buf[0]; i++) take(r, &buf[i]);
        if (n <= 0) { if (last) return NULL; usleep(300); }
    }
}

static shared_t *rings(void) {
    int err = 0;
    crc_init();
    shared_t *sh = map_rings(&err);
    if (!sh) { printf("SKIP the rings: %s\n", strerror(err)); exit(2); }
    return sh;
}

/* 11: two producers at speed, the sender, the pipe's reader and a reader of
 * the snapshots beside them. */
static int race(double seconds) {
    shared_t *sh = rings();
    int fd[2];
    pthread_t t[4];
    reader_t r = {0};
    static sender_t s;
    if (pipe2(fd, O_NONBLOCK)) return 2;
    r.fd = fd[0];
    s.fd = fd[1];
    pthread_create(&t[0], NULL, make_beats, sh);
    pthread_create(&t[1], NULL, make_writes, sh);
    pthread_create(&t[2], NULL, read_snaps, sh);
    pthread_create(&t[3], NULL, read_pipe, &r);
    uint64_t end = now_ns() + (uint64_t)(seconds * 1e9), due = 0, now;
    while ((now = now_ns()) < end) { round_once(&s, sh, now, &due); usleep(50); }
    atomic_store(&stop_make, 1);
    for (int i = 0; i < 3; i++) pthread_join(t[i], NULL);
    for (int i = 0; i < 40; i++) { round_once(&s, sh, now_ns(), &due); usleep(2000); }
    atomic_store(&stop_read, 1);
    pthread_join(t[3], NULL);
    printf("race: beats %llu writes %llu, read %llu + %llu, stands %llu, snapshots %llu (not cleared up %llu), "
           "not one generation %llu, bad records %llu\n",
           (unsigned long long)sh->p[0].seq, (unsigned long long)sh->p[1].seq, (unsigned long long)r.got[0],
           (unsigned long long)r.got[1], (unsigned long long)r.stands, (unsigned long long)snaps,
           (unsigned long long)unclear, (unsigned long long)torn, (unsigned long long)r.bad);
    NEED(!torn, "a stand mixed two generations");
    NEED(!r.bad, "a torn, repeated or reordered record");
    NEED(snaps > 1000 && r.stands > 5 && r.got[0] > 1000 && r.got[1] > 1000, "too little was read to say anything");
    for (int i = 0; i < 2; i++) {
        producer_t *p = &sh->p[i];
        NEED(p->done == p->seq || atomic_load(&p->lost_ring), "ring %d not worked off", i);
        NEED(r.got[i] + atomic_load(&p->lost_ring) + p->lost_pipe == p->seq, "ring %d: a loss nobody counted", i);
    }
    return 0;
}

/* 12: a million notes in a thread that no system call survives, without one
 * page fault; the start of the thread and its first note are apart. */
static atomic_int warm, go, done_notes;
static atomic_int tid;
static const char *bad_call;

static void *noting(void *a) {
    (void)a;
    atomic_store(&tid, (int)syscall(SYS_gettid));
    stallnote_begin("mdi");
    stallnote_end(0);
    now_ns();
    struct sock_filter kill = BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS);
    struct sock_fprog prog = {1, &kill};
    atomic_store(&warm, 1);
    while (!atomic_load(&go)) {}
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || syscall(SYS_seccomp, SECCOMP_SET_MODE_FILTER, 0, &prog)) {
        atomic_store(&done_notes, -1);
        return NULL;
    }
    if (bad_call) syscall(SYS_getpid); /* the counter-check: this must kill */
    atomic_store(&warm, 2);
    while (atomic_load(&go) != 2) {}
    for (int i = 0; i < 1000000; i++) {
        stallnote_begin("set_teleop_enable"); /* longer than a kind's 16 bytes */
        stallnote_end(i % 3);
    }
    atomic_store(&done_notes, 1);
    for (;;) {} /* its exit would be a system call */
}
static int faults(long out[2]) {
    char path[64], line[1024];
    snprintf(path, sizeof path, "/proc/self/task/%d/stat", atomic_load(&tid));
    FILE *f = fopen(path, "r");
    if (!f || !fgets(line, sizeof line, f)) return 0;
    fclose(f);
    char *c = strrchr(line, ')');
    return c && sscanf(c + 2, "%*c %*d %*d %*d %*d %*d %*u %ld %*u %ld", &out[0], &out[1]) == 2;
}
static int quiet(void) {
    int fd[2];
    long a[2], b[2];
    pthread_t t;
    if (pipe2(fd, O_NONBLOCK)) return 2;
    int rc = stallnote_start_fd(fd[1]);
    if (rc) { printf("SKIP the start: %s\n", strerror(-rc)); return 2; }
    NEED(stallnote_start_fd(fd[1]) == -EALREADY, "a second start");
    pthread_create(&t, NULL, noting, NULL);
    while (atomic_load(&warm) != 1) usleep(100);
    atomic_store(&go, 1);
    while (atomic_load(&warm) != 2) { if (atomic_load(&done_notes) < 0) { puts("SKIP seccomp"); return 2; } usleep(100); }
    if (!faults(a)) return 2;
    uint64_t t0 = now_ns();
    atomic_store(&go, 2);
    while (!atomic_load(&done_notes)) usleep(1000);
    uint64_t dt = now_ns() - t0;
    if (!faults(b)) return 2;
    printf("quiet: 2000000 notes, no system call, faults %ld/%ld -> %ld/%ld, %.0f ns a note\n",
           a[0], a[1], b[0], b[1], (double)dt / 2e6);
    NEED(a[0] == b[0] && a[1] == b[1], "a page fault inside the notes");
    fflush(stdout);
    _exit(0);
}

/* The single cases, round by round. */
static int one(int fd, rec_t *r) { return read(fd, r, sizeof *r) == (ssize_t)sizeof *r; }
static int stand(int fd, rec_t r[STAND_PARTS]) {
    for (int i = 0; i < STAND_PARTS; i++)
        if (!one(fd, &r[i]) || r[i].type != T_STAND || r[i].part != i || r[i].parts != STAND_PARTS
            || r[i].seq != r[0].seq || r[i].crc != crc32_of(&r[i], offsetof(rec_t, crc))) return 0;
    return 1;
}
static int cases(void) {
    int fd[2];
    rec_t r[STAND_PARTS], x;
    uint64_t due = 0, now = 1;
    static sender_t s;
    if (pipe2(fd, O_NONBLOCK)) return 2;
    s.fd = fd[1];

    /* 16: a full ring, then a begin; a full ring, then the last beat */
    shared_t *sh = rings();
    producer_t *pl = &sh->p[P_LOOP], *pw = &sh->p[P_WRITE];
    for (uint64_t i = 1; i <= RING; i++) put_beat(pl, i, 1, 9, 8);
    put_beat(pl, 777, 0, 9, 8);
    for (uint64_t i = 1; i <= RING / 2; i++) { put_begin(pw, i, 1, 2); put_end(pw, i, 0, 5); }
    put_begin(pw, 888, 3, 4);
    round_once(&s, sh, now, &due);
    NEED(stand(fd[0], r), "no stand first");
    NEED(r[1].w[0] == RING + 1 && r[1].w[1] == 0 && r[1].w[2] == 1, "the loop's counts");
    NEED(r[2].w[0] == 0 && r[2].w[1] == 777, "the lost last beat is not named");
    NEED(r[4].w[0] == 3 && r[4].w[3] == 888 && r[4].w[2] == r[5].w[0] + 1, "the lost begin is not open");
    NEED(r[6].w[2] == 0 && r[6].w[3] == 1, "an end in the ring named as refused");

    /* one write per ring and round */
    int n = 0;
    while (one(fd[0], &x)) n++;
    NEED(n == 2 * BATCH, "%d records in one round", n);

    /* a full ring refuses an end: counted as an end, and the last one is not in the ring */
    while (atomic_load(&pw->head) - atomic_load(&pw->tail) < RING) push(pw, 1, T_BEGIN, 0, 0, 0, 0, 0, 0, 0);
    put_end(pw, 900, 0, 12);
    send_stand(&s, sh);
    NEED(stand(fd[0], r), "stand");
    NEED(r[6].w[0] == RING / 2 + 1 && r[6].w[2] == 1 && r[6].w[3] == 0, "a refused end is not named as refused");

    /* 18: the ring worked off, then an end: the stand's boundary lies before it */
    for (int i = 0; i < 8; i++) round_once(&s, sh, now, &due);
    while (one(fd[0], &x)) {}
    put_begin(pw, 920, 1, 2);
    put_end(pw, 930, 0, 42);
    send_stand(&s, sh);
    NEED(stand(fd[0], r), "stand");
    NEED(r[3].w[1] < r[3].w[0] && r[6].w[1] + 1 == r[6].w[0] - r[6].w[2] && r[6].w[3] == 1, "an end counted as worked off before it was");
    round_once(&s, sh, now, &due);
    send_stand(&s, sh);
    while (one(fd[0], &x) && x.type != T_STAND) {}
    NEED(x.part == 0, "stand");
    for (int i = 1; i < STAND_PARTS; i++) one(fd[0], &r[i]);
    NEED(r[3].w[1] == r[3].w[0] && r[6].w[1] == r[6].w[0] - r[6].w[2], "the end was worked off");

    /* 4/19: no room: the stand is due, nothing goes before it, no record is
     * lost while the ring holds it, and the newest state goes first */
    memset(&x, 0, sizeof x);
    while (write(fd[1], &x, sizeof x) > 0) {}
    put_begin(pw, 950, 5, 6);
    due = 0;
    uint64_t no = s.stand_no;
    for (int i = 0; i < 3; i++) round_once(&s, sh, now, &due);
    NEED(s.stand_no == no + 3 && pw->lost_pipe == 0, "a record went, or was lost, before the stand");
    put_end(pw, 960, 1, 10);
    while (one(fd[0], &x)) {}
    round_once(&s, sh, now, &due);
    NEED(stand(fd[0], r), "the stand is not first after the jam");
    NEED(r[0].w[1] == 3 && r[5].w[2] == 960 && r[5].w[1] == 1, "not the newest state");
    NEED(one(fd[0], &x) && x.type == T_BEGIN && x.t_ns == 950, "the begin kept in the ring");
    while (one(fd[0], &x)) {}

    /* 20: a producer standing inside its note */
    snap_open(pl);
    put_begin(pw, 970, 7, 7);
    due = 0;
    round_once(&s, sh, now, &due);
    NEED(stand(fd[0], r), "stand");
    NEED(r[1].code == 0 && r[2].code == 0 && r[2].w[1] == 0, "a half-written part passed as read");
    NEED(r[4].code == 1 && r[4].w[3] == 970, "the other producer's part");
    NEED(one(fd[0], &x) && x.type == T_BEGIN, "the other ring is not served");
    snap_close(pl);

    /* a second thread never writes into a ring it does not own */
    atomic_store(&pl->owner, (uintptr_t)1);
    NEED(!owns(pl) && atomic_load(&pl->foreign) == 1, "a foreign note");
    puts("cases: hold");
    return 0;
}

int main(int argc, char **argv) {
    const char *mode = argc > 1 ? argv[1] : "";
    if (!strcmp(mode, "race")) return race(argc > 2 ? atof(argv[2]) : 2);
    if (!strcmp(mode, "quiet")) return quiet();
    if (!strcmp(mode, "quiet-counter")) { bad_call = "getpid"; return quiet(); }
    if (!strcmp(mode, "cases")) return cases();
    fprintf(stderr, "usage: %s race [seconds] | quiet | quiet-counter | cases\n", argv[0]);
    return 2;
}
