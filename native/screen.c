/* The screen keeper: shows the program's windows on a phone. The main window fills the screen, dialogs sit in the middle.
   It passes touches on and reports which part of the picture changed. usage: screen SOCKET
   To the phone side: 'D' x y w h (changed), 'S' w h (the screen has this size now). From it: 'M' x y, 'B' button down, 'S' w h, 'A' (picture shown). */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/XTest.h>
#include <X11/extensions/Xdamage.h>
#include <X11/extensions/Xrandr.h>

enum { MAX = 64 };
struct win { Window id; int dialog, w, h; };
static struct win wins[MAX];                               /* in the order they were shown; the last is in front */
static int count, SW, SH, peer = -1, waiting, dirty;
static Display *d;
static Window root;
static Damage damage;
static RRMode mode;
static Atom PROTOCOLS, TAKE_FOCUS, DELETE, WM_STATE_, ACTIVE, TYPE, TYPE_DIALOG, STATE, MAXV, MAXH, FULL, CLIENTS, WORK, CHECK, NAME, UTF8, SUPPORTED;
static int bx0, by0, bx1, by1;                             /* what changed since the last report */

static int calm(Display *x, XErrorEvent *e) { (void) x; (void) e; return 0; }     /* a window may be gone before we get to it */

static void tell(char what, int a, int b, int c, int e)
{
    int32_t m[5] = {what, a, b, c, e};
    if (peer >= 0 && send(peer, m, sizeof m, MSG_NOSIGNAL) != (ssize_t) sizeof m) { close(peer); peer = -1; }
}

static void changed(int x, int y, int w, int h)
{
    if (!dirty) { bx0 = x; by0 = y; bx1 = x + w; by1 = y + h; dirty = 1; return; }
    if (x < bx0) bx0 = x;
    if (y < by0) by0 = y;
    if (x + w > bx1) bx1 = x + w;
    if (y + h > by1) by1 = y + h;
}

static struct win *find(Window id)
{
    for (int i = 0; i < count; i++) if (wins[i].id == id) return &wins[i];
    return NULL;
}

static int speaks(Window w, Atom what)
{
    Atom *a; int n, yes = 0;
    if (!XGetWMProtocols(d, w, &a, &n)) return 0;
    for (int i = 0; i < n; i++) yes |= a[i] == what;
    XFree(a);
    return yes;
}

static void message(Window w, Atom what)
{
    XEvent e = {0};
    e.xclient.type = ClientMessage; e.xclient.window = w; e.xclient.message_type = PROTOCOLS; e.xclient.format = 32;
    e.xclient.data.l[0] = what; e.xclient.data.l[1] = CurrentTime;
    XSendEvent(d, w, False, NoEventMask, &e);
}

static void front(void)
{
    Window ids[MAX], now = None;
    for (int i = 0; i < count; i++) ids[i] = wins[i].id;
    XChangeProperty(d, root, CLIENTS, XA_WINDOW, 32, PropModeReplace, (unsigned char *) ids, count);
    if (count) {
        now = wins[count - 1].id;
        XRaiseWindow(d, now);
        XSetInputFocus(d, now, RevertToPointerRoot, CurrentTime);
        if (speaks(now, TAKE_FOCUS)) message(now, TAKE_FOCUS);
    } else
        XSetInputFocus(d, PointerRoot, RevertToPointerRoot, CurrentTime);
    XChangeProperty(d, root, ACTIVE, XA_WINDOW, 32, PropModeReplace, (unsigned char *) &now, 1);
}

static void place(struct win *w)
{
    int W = SW, H = SH;
    XEvent e = {0};
    if (w->dialog) { W = w->w < SW ? w->w : SW; H = w->h < SH ? w->h : SH; }
    int x = (SW - W) / 2, y = (SH - H) / 2;
    XMoveResizeWindow(d, w->id, x, y, W, H);
    e.xconfigure.type = ConfigureNotify; e.xconfigure.event = e.xconfigure.window = w->id;
    e.xconfigure.x = x; e.xconfigure.y = y; e.xconfigure.width = W; e.xconfigure.height = H;
    XSendEvent(d, w->id, False, StructureNotifyMask, &e);
}

static int is_dialog(Window w)
{
    Window owner; Atom t; int f; unsigned long n, left; unsigned char *p = NULL; int yes = 0;
    if (XGetTransientForHint(d, w, &owner) && owner != None && owner != root) yes = 1;
    if (XGetWindowProperty(d, w, TYPE, 0, 8, False, XA_ATOM, &t, &f, &n, &left, &p) == Success && p) {
        for (unsigned long i = 0; i < n; i++) yes |= ((Atom *) p)[i] == TYPE_DIALOG;
        XFree(p);
    }
    return yes;
}

static int wants_full(Window w)                            /* a slide show covers everything, even though it belongs to another window */
{
    Atom t; int f; unsigned long n, left; unsigned char *p = NULL; int yes = 0;
    if (XGetWindowProperty(d, w, STATE, 0, 32, False, XA_ATOM, &t, &f, &n, &left, &p) == Success && p) {
        for (unsigned long i = 0; i < n; i++) yes |= ((Atom *) p)[i] == FULL;
        XFree(p);
    }
    return yes;
}

static void show(Window id)
{
    XWindowAttributes a; long st[2] = {NormalState, None};
    struct win *w = find(id);
    if (!w) {
        if (count == MAX || !XGetWindowAttributes(d, id, &a)) return;
        w = &wins[count++];
        w->id = id; w->w = a.width; w->h = a.height;
        w->dialog = is_dialog(id) && !wants_full(id);
        XSelectInput(d, id, PropertyChangeMask);
    }
    place(w);
    XChangeProperty(d, id, WM_STATE_, WM_STATE_, 32, PropModeReplace, (unsigned char *) st, 2);
    if (!w->dialog && !wants_full(id)) { Atom m[2] = {MAXV, MAXH}; XChangeProperty(d, id, STATE, XA_ATOM, 32, PropModeReplace, (unsigned char *) m, 2); }
    XMapWindow(d, id);
    front();
}

static void gone(Window id)
{
    struct win *w = find(id);
    if (!w) return;
    memmove(w, w + 1, (char *) &wins[--count] - (char *) w);
    front();
}

static void size(int w, int h)
{
    int maxw, maxh, minw, minh;
    char name[32];
    XRRGetScreenSizeRange(d, root, &minw, &minh, &maxw, &maxh);
    if (w > maxw) w = maxw;
    if (h > maxh) h = maxh;
    if (w < 200 || h < 120 || (w == SW && h == SH)) { tell('S', SW, SH, 0, 0); return; }
    XGrabServer(d);
    XRRScreenResources *r = XRRGetScreenResources(d, root);
    RRCrtc crtc = r->crtcs[0]; RROutput out = r->outputs[0];
    XRRSetCrtcConfig(d, r, crtc, CurrentTime, 0, 0, None, RR_Rotate_0, NULL, 0);
    XRRSetScreenSize(d, root, w, h, w * 254 / 1600, h * 254 / 1600);
    XRRModeInfo m = {0};
    m.width = w; m.height = h; m.hTotal = w; m.vTotal = h; m.dotClock = (unsigned long) w * h * 60;
    m.name = name; m.nameLength = snprintf(name, sizeof name, "%dx%d-%ld", w, h, (long) time(NULL) * 1000 + rand() % 1000);
    RRMode old = mode;
    mode = XRRCreateMode(d, root, &m);
    XRRAddOutputMode(d, out, mode);
    XRRSetCrtcConfig(d, r, crtc, CurrentTime, 0, 0, mode, RR_Rotate_0, &out, 1);
    if (old) { XRRDeleteOutputMode(d, out, old); XRRDestroyMode(d, old); }
    XRRFreeScreenResources(r);
    XUngrabServer(d);
    SW = w; SH = h;
    long area[4] = {0, 0, w, h};
    XChangeProperty(d, root, WORK, XA_CARDINAL, 32, PropModeReplace, (unsigned char *) area, 4);
    for (int i = 0; i < count; i++) place(&wins[i]);
    XSync(d, False);
    tell('S', SW, SH, 0, 0);
    changed(0, 0, SW, SH);
}

static void handle(XEvent *e, int dam)
{
    struct win *w;
    if (e->type == dam) {
        XserverRegion r = 0;
        (void) r;
        XDamageNotifyEvent *n = (void *) e;
        changed(n->area.x, n->area.y, n->area.width, n->area.height);
        if (!n->more) XDamageSubtract(d, damage, None, None);
        return;
    }
    switch (e->type) {
    case MapRequest: show(e->xmaprequest.window); break;
    case UnmapNotify: gone(e->xunmap.window); break;
    case DestroyNotify: gone(e->xdestroywindow.window); break;
    case ConfigureRequest: {
        XConfigureRequestEvent *c = &e->xconfigurerequest;
        if ((w = find(c->window))) {
            if (c->value_mask & CWWidth) w->w = c->width;
            if (c->value_mask & CWHeight) w->h = c->height;
            place(w);
        } else {
            XWindowChanges v = {c->x, c->y, c->width, c->height, 0, c->above, c->detail};
            XConfigureWindow(d, c->window, c->value_mask & (CWX | CWY | CWWidth | CWHeight), &v);
        }
        break;
    }
    case ClientMessage:
        if ((w = find(e->xclient.window))) {
            if (e->xclient.message_type == ACTIVE) { struct win t = *w; memmove(w, w + 1, (char *) &wins[count - 1] - (char *) w); wins[count - 1] = t; front(); }
            else if (e->xclient.message_type == STATE) {
                long on = e->xclient.data.l[0]; Atom a = e->xclient.data.l[1], b = e->xclient.data.l[2], keep[3] = {MAXV, MAXH, FULL};
                if (a == FULL || b == FULL) XChangeProperty(d, w->id, STATE, XA_ATOM, 32, PropModeReplace, (unsigned char *) keep, on ? 3 : 2);
            }
        }
        break;
    }
}

static int listen_at(const char *path)
{
    struct sockaddr_un a = {.sun_family = AF_UNIX};
    int s = socket(AF_UNIX, SOCK_STREAM, 0);
    strncpy(a.sun_path, path, sizeof a.sun_path - 1);
    unlink(path);
    if (s < 0 || bind(s, (struct sockaddr *) &a, sizeof a) || listen(s, 2)) { perror(path); exit(1); }
    return s;
}

static long ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000 + t.tv_nsec / 1000000; }

int main(int argc, char **argv)
{
    int ev, er, server;
    char in[4096]; size_t have = 0;
    long sent = 0, alone = ms() + 52000;                   /* when the phone side has been gone for 8 seconds (60 at the start), so are we */

    if (argc < 2) return 2;
    for (int i = 0; i < 400 && !(d = XOpenDisplay(NULL)); i++) usleep(25000);
    if (!d) { fprintf(stderr, "screen: no display\n"); return 1; }
    XSetErrorHandler(calm);
    root = DefaultRootWindow(d);
    SW = DisplayWidth(d, 0); SH = DisplayHeight(d, 0);
#define A(v, n) v = XInternAtom(d, n, False)
    A(PROTOCOLS, "WM_PROTOCOLS"); A(TAKE_FOCUS, "WM_TAKE_FOCUS"); A(DELETE, "WM_DELETE_WINDOW"); A(WM_STATE_, "WM_STATE"); A(ACTIVE, "_NET_ACTIVE_WINDOW");
    A(TYPE, "_NET_WM_WINDOW_TYPE"); A(TYPE_DIALOG, "_NET_WM_WINDOW_TYPE_DIALOG"); A(STATE, "_NET_WM_STATE"); A(MAXV, "_NET_WM_STATE_MAXIMIZED_VERT");
    A(MAXH, "_NET_WM_STATE_MAXIMIZED_HORZ"); A(FULL, "_NET_WM_STATE_FULLSCREEN"); A(CLIENTS, "_NET_CLIENT_LIST"); A(WORK, "_NET_WORKAREA");
    A(CHECK, "_NET_SUPPORTING_WM_CHECK"); A(NAME, "_NET_WM_NAME"); A(UTF8, "UTF8_STRING"); A(SUPPORTED, "_NET_SUPPORTED");
    Window me = XCreateSimpleWindow(d, root, -9, -9, 1, 1, 0, 0, 0);
    XChangeProperty(d, root, CHECK, XA_WINDOW, 32, PropModeReplace, (unsigned char *) &me, 1);
    XChangeProperty(d, me, CHECK, XA_WINDOW, 32, PropModeReplace, (unsigned char *) &me, 1);
    XChangeProperty(d, me, NAME, UTF8, 8, PropModeReplace, (unsigned char *) "screen", 6);
    Atom sup[] = {CHECK, ACTIVE, TYPE, TYPE_DIALOG, STATE, MAXV, MAXH, FULL, CLIENTS, WORK};
    XChangeProperty(d, root, SUPPORTED, XA_ATOM, 32, PropModeReplace, (unsigned char *) sup, sizeof sup / sizeof *sup);
    XSetWindowBackground(d, root, 0xb4babd); XClearWindow(d, root);
    XSelectInput(d, root, SubstructureRedirectMask | SubstructureNotifyMask);
    XDamageQueryExtension(d, &ev, &er);
    damage = XDamageCreate(d, root, XDamageReportBoundingBox);
    server = listen_at(argv[1]);
    XSync(d, False);

    for (;;) {
        while (XPending(d)) { XEvent e; XNextEvent(d, &e); handle(&e, ev + XDamageNotify); }
        int slow = waiting && ms() - sent < 500;           /* one picture at a time; a lost answer only costs half a second */
        if (dirty && peer >= 0 && !slow) {
            if (bx0 < 0) bx0 = 0;
            if (by0 < 0) by0 = 0;
            if (bx1 > SW) bx1 = SW;
            if (by1 > SH) by1 = SH;
            if (bx1 > bx0 && by1 > by0) { tell('D', bx0, by0, bx1 - bx0, by1 - by0); waiting = 1; sent = ms(); }
            dirty = 0;
        }
        XFlush(d);
        struct pollfd p[3] = {{ConnectionNumber(d), POLLIN, 0}, {server, POLLIN, 0}, {peer, POLLIN, 0}};
        if (XPending(d)) continue;
        if (poll(p, peer >= 0 ? 3 : 2, peer < 0 ? 1000 : dirty ? 100 : -1) < 0 && errno != EINTR) return 1;
        if (peer >= 0) alone = ms();
        else if (ms() - alone > 8000) return 0;
        if (p[0].revents & (POLLHUP | POLLERR)) return 0;
        if (p[1].revents & POLLIN) {
            if (peer >= 0) close(peer);
            peer = accept4(server, NULL, NULL, SOCK_CLOEXEC); have = 0; waiting = 0;
            tell('S', SW, SH, 0, 0); changed(0, 0, SW, SH);
        } else if (peer >= 0 && p[2].revents) {
            ssize_t n = recv(peer, in + have, sizeof in - have, 0);
            if (n <= 0) { close(peer); peer = -1; continue; }
            have += n;
            size_t at = 0;
            for (; have - at >= 12; at += 12) {
                int32_t m[3];
                memcpy(m, in + at, 12);
                switch (m[0]) {
                case 'M': XTestFakeMotionEvent(d, 0, m[1], m[2], CurrentTime); break;
                case 'B': XTestFakeButtonEvent(d, m[1], m[2], CurrentTime); break;
                case 'S': size(m[1], m[2]); break;
                case 'A': waiting = 0; break;
                case 'Q': if (count && speaks(wins[count - 1].id, DELETE)) message(wins[count - 1].id, DELETE); break;
                }
            }
            memmove(in, in + at, have -= at);
        }
    }
}
