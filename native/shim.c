/* Loaded into every part of the program. Android refuses a few system calls that ordinary Linux programs make, by raising SIGSYS.
   Here such a call gets its modern equivalent, or the answer "not available", which the C library knows how to handle. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

#ifdef __aarch64__
#define ARG(u, n) ((u)->uc_mcontext.regs[n])
#define RESULT(u) ((u)->uc_mcontext.regs[0])
static long call(long nr, long a, long b, long c, long d, long e, long f)
{
    register long x8 __asm__("x8") = nr, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c, x3 __asm__("x3") = d, x4 __asm__("x4") = e, x5 __asm__("x5") = f;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory", "cc");
    return x0;
}
#else
static const int order[] = {REG_RDI, REG_RSI, REG_RDX, REG_R10, REG_R8};
#define ARG(u, n) ((u)->uc_mcontext.gregs[order[n]])
#define RESULT(u) ((u)->uc_mcontext.gregs[REG_RAX])
static long call(long nr, long a, long b, long c, long d, long e, long f)
{
    register long r10 __asm__("r10") = d, r8 __asm__("r8") = e, r9 __asm__("r9") = f;
    long r;
    __asm__ volatile("syscall" : "=a"(r) : "0"(nr), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8), "r"(r9) : "rcx", "r11", "memory");
    return r;
}
#endif

static void refused(int sig, siginfo_t *info, void *context)
{
    ucontext_t *u = context;
    long a = ARG(u, 0), b = ARG(u, 1), c = ARG(u, 2), r = -ENOSYS;

    (void) sig;
    switch (info->si_syscall) {
    case __NR_accept: r = call(__NR_accept4, a, b, c, 0, 0, 0); break;
#ifdef __x86_64__
    case __NR_open: r = call(__NR_openat, AT_FDCWD, a, b, c, 0, 0); break;
    case __NR_creat: r = call(__NR_openat, AT_FDCWD, a, O_CREAT | O_WRONLY | O_TRUNC, b, 0, 0); break;
    case __NR_stat: r = call(__NR_newfstatat, AT_FDCWD, a, b, 0, 0, 0); break;
    case __NR_lstat: r = call(__NR_newfstatat, AT_FDCWD, a, b, AT_SYMLINK_NOFOLLOW, 0, 0); break;
    case __NR_access: r = call(__NR_faccessat, AT_FDCWD, a, b, 0, 0, 0); break;
    case __NR_pipe: r = call(__NR_pipe2, a, 0, 0, 0, 0, 0); break;
    case __NR_dup2: r = a == b ? a : call(__NR_dup3, a, b, 0, 0, 0, 0); break;
    case __NR_rename: r = call(__NR_renameat, AT_FDCWD, a, AT_FDCWD, b, 0, 0); break;
    case __NR_mkdir: r = call(__NR_mkdirat, AT_FDCWD, a, b, 0, 0, 0); break;
    case __NR_rmdir: r = call(__NR_unlinkat, AT_FDCWD, a, AT_REMOVEDIR, 0, 0, 0); break;
    case __NR_unlink: r = call(__NR_unlinkat, AT_FDCWD, a, 0, 0, 0, 0); break;
    case __NR_symlink: r = call(__NR_symlinkat, a, AT_FDCWD, b, 0, 0, 0); break;
    case __NR_readlink: r = call(__NR_readlinkat, AT_FDCWD, a, b, c, 0, 0); break;
    case __NR_link: r = call(__NR_linkat, AT_FDCWD, a, AT_FDCWD, b, 0, 0); break;
    case __NR_chmod: r = call(__NR_fchmodat, AT_FDCWD, a, b, 0, 0, 0); break;
    case __NR_getpgrp: r = call(__NR_getpgid, 0, 0, 0, 0, 0, 0); break;
    case __NR_epoll_create: r = call(__NR_epoll_create1, 0, 0, 0, 0, 0, 0); break;
    case __NR_eventfd: r = call(__NR_eventfd2, a, 0, 0, 0, 0, 0); break;
    case __NR_epoll_wait: r = call(__NR_epoll_pwait, a, b, c, ARG(u, 3), 0, 8); break;
    case __NR_poll: {
        struct timespec t = {(int) c / 1000, (int) c % 1000 * 1000000L};
        r = call(__NR_ppoll, a, b, (int) c < 0 ? 0 : (long) &t, 0, 8, 0);
        break;
    }
    case __NR_select: {
        struct timeval *v = (void *) ARG(u, 4);
        struct timespec t = {0, 0};
        if (v) { t.tv_sec = v->tv_sec + v->tv_usec / 1000000; t.tv_nsec = v->tv_usec % 1000000 * 1000; }
        r = call(__NR_pselect6, a, b, c, ARG(u, 3), v ? (long) &t : 0, 0);
        break;
    }
    case __NR_pause: r = call(__NR_ppoll, 0, 0, 0, 0, 8, 0); break;
    case __NR_alarm: {
        struct itimerval n = {{0, 0}, {a, 0}}, o = {{0, 0}, {0, 0}};
        r = call(__NR_setitimer, ITIMER_REAL, (long) &n, (long) &o, 0, 0, 0);
        if (r == 0) r = o.it_value.tv_sec + (o.it_value.tv_usec > 0);
        break;
    }
    case __NR_fork: case __NR_vfork: r = call(__NR_clone, SIGCHLD, 0, 0, 0, 0, 0); break;
    case __NR_chown: r = call(__NR_fchownat, AT_FDCWD, a, b, c, 0, 0); break;
    case __NR_lchown: r = call(__NR_fchownat, AT_FDCWD, a, b, c, AT_SYMLINK_NOFOLLOW, 0); break;
    case __NR_mknod: r = call(__NR_mknodat, AT_FDCWD, a, b, c, 0, 0); break;
    case __NR_utimes: {
        struct timeval *v = (void *) b;
        struct timespec t[2];
        if (v) for (int i = 0; i < 2; i++) { t[i].tv_sec = v[i].tv_sec; t[i].tv_nsec = v[i].tv_usec * 1000; }
        r = call(__NR_utimensat, AT_FDCWD, a, v ? (long) t : 0, 0, 0, 0);
        break;
    }
    case __NR_signalfd: r = call(__NR_signalfd4, a, b, 8, 0, 0, 0); break;
    case __NR_inotify_init: r = call(__NR_inotify_init1, 0, 0, 0, 0, 0, 0); break;
#endif
    }
    RESULT(u) = r;
}

/* Other parts of the program may not take this signal over. */
int sigaction(int sig, const struct sigaction *new, struct sigaction *old)
{
    static int (*real)(int, const struct sigaction *, struct sigaction *);

    if (!real)
        real = dlsym(RTLD_NEXT, "sigaction");
    return real(sig, sig == SIGSYS && new && new->sa_sigaction != refused ? NULL : new, old);
}

/* Nor may a thread hold it back: a refused call would then end the whole program. */
static int masked(const char *name, int how, const sigset_t *set, sigset_t *old)
{
    int (*real)(int, const sigset_t *, sigset_t *) = dlsym(RTLD_NEXT, name);
    sigset_t open;

    if (set && how != SIG_UNBLOCK) {
        open = *set;
        sigdelset(&open, SIGSYS);
        set = &open;
    }
    return real(how, set, old);
}

int pthread_sigmask(int how, const sigset_t *set, sigset_t *old) { return masked("pthread_sigmask", how, set, old); }
int sigprocmask(int how, const sigset_t *set, sigset_t *old) { return masked("sigprocmask", how, set, old); }

__attribute__((constructor)) static void start(void)
{
    struct sigaction s;

    memset(&s, 0, sizeof s);
    s.sa_sigaction = refused;
    s.sa_flags = SA_SIGINFO | SA_NODEFER | SA_RESTART;
    sigaction(SIGSYS, &s, NULL);
}
