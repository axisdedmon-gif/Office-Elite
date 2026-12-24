/* Loaded into every part of the program. Android refuses a few system calls that ordinary Linux programs make, by raising SIGSYS.
   Here such a call gets its modern equivalent, or the answer "not available", which the C library knows how to handle. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <string.h>
#include <sys/syscall.h>
#include <ucontext.h>
#include <unistd.h>

#ifdef __aarch64__
#define ARG(u, n) ((u)->uc_mcontext.regs[n])
#define RESULT(u) ((u)->uc_mcontext.regs[0])
static long call(long nr, long a, long b, long c, long d, long e)
{
    register long x8 __asm__("x8") = nr, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c, x3 __asm__("x3") = d, x4 __asm__("x4") = e;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4) : "memory", "cc");
    return x0;
}
#else
static const int order[] = {REG_RDI, REG_RSI, REG_RDX, REG_R10, REG_R8};
#define ARG(u, n) ((u)->uc_mcontext.gregs[order[n]])
#define RESULT(u) ((u)->uc_mcontext.gregs[REG_RAX])
static long call(long nr, long a, long b, long c, long d, long e)
{
    register long r10 __asm__("r10") = d, r8 __asm__("r8") = e;
    long r;
    __asm__ volatile("syscall" : "=a"(r) : "0"(nr), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8) : "rcx", "r11", "memory");
    return r;
}
#endif

static void refused(int sig, siginfo_t *info, void *context)
{
    ucontext_t *u = context;
    long a = ARG(u, 0), b = ARG(u, 1), c = ARG(u, 2), r = -ENOSYS;

    (void) sig;
    switch (info->si_syscall) {
    case __NR_accept: r = call(__NR_accept4, a, b, c, 0, 0); break;
#ifdef __x86_64__
    case __NR_open: r = call(__NR_openat, AT_FDCWD, a, b, c, 0); break;
    case __NR_creat: r = call(__NR_openat, AT_FDCWD, a, O_CREAT | O_WRONLY | O_TRUNC, b, 0); break;
    case __NR_stat: r = call(__NR_newfstatat, AT_FDCWD, a, b, 0, 0); break;
    case __NR_lstat: r = call(__NR_newfstatat, AT_FDCWD, a, b, AT_SYMLINK_NOFOLLOW, 0); break;
    case __NR_access: r = call(__NR_faccessat, AT_FDCWD, a, b, 0, 0); break;
    case __NR_pipe: r = call(__NR_pipe2, a, 0, 0, 0, 0); break;
    case __NR_dup2: r = a == b ? a : call(__NR_dup3, a, b, 0, 0, 0); break;
    case __NR_rename: r = call(__NR_renameat, AT_FDCWD, a, AT_FDCWD, b, 0); break;
    case __NR_mkdir: r = call(__NR_mkdirat, AT_FDCWD, a, b, 0, 0); break;
    case __NR_rmdir: r = call(__NR_unlinkat, AT_FDCWD, a, AT_REMOVEDIR, 0, 0); break;
    case __NR_unlink: r = call(__NR_unlinkat, AT_FDCWD, a, 0, 0, 0); break;
    case __NR_symlink: r = call(__NR_symlinkat, a, AT_FDCWD, b, 0, 0); break;
    case __NR_readlink: r = call(__NR_readlinkat, AT_FDCWD, a, b, c, 0); break;
    case __NR_link: r = call(__NR_linkat, AT_FDCWD, a, AT_FDCWD, b, 0); break;
    case __NR_chmod: r = call(__NR_fchmodat, AT_FDCWD, a, b, 0, 0); break;
    case __NR_getpgrp: r = call(__NR_getpgid, 0, 0, 0, 0, 0); break;
    case __NR_epoll_create: r = call(__NR_epoll_create1, 0, 0, 0, 0, 0); break;
    case __NR_eventfd: r = call(__NR_eventfd2, a, 0, 0, 0, 0); break;
    case __NR_inotify_init: r = call(__NR_inotify_init1, 0, 0, 0, 0, 0); break;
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
