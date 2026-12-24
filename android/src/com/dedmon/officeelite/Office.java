package com.dedmon.officeelite;

import android.app.Application;
import android.content.res.AssetFileDescriptor;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.system.Os;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.IntBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.TimeZone;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Runs the office program: unpacks it once, starts it, and keeps the two lines to it (its screen, and its messages). */
public class Office extends Application {
    interface Listener {
        void progress(int percent);
        void screenReady(int w, int h);
        void changed(int x, int y, int w, int h);
        void message(JSONObject m);
        void ended(int code, String log);
    }

    static final int STOPPED = 0, STARTING = 1, RUNNING = 2;
    final Handler main = new Handler(Looper.getMainLooper());
    volatile Listener listener;
    volatile int state = STOPPED;
    int side, scale;                                       // of the program's screen
    volatile int width, height;
    IntBuffer picture;                                     // the program's screen as it is in memory
    int stride;
    private Handler out;
    private OutputStream screenOut, appOut;
    private final List<Process> all = new ArrayList<>();
    private final List<JSONObject> later = new ArrayList<>();

    @Override public void onCreate() {
        super.onCreate();
        HandlerThread t = new HandlerThread("out");
        t.start();
        out = new Handler(t.getLooper());
    }

    File file(String name) {
        return new File(getFilesDir(), name);
    }

    // ------------------------------------------------------------ first start: unpack

    private String wanted() throws IOException {
        try (InputStream in = getAssets().open("version")) {
            byte[] b = new byte[64];
            int n = in.read(b);
            return new String(b, 0, Math.max(0, n), StandardCharsets.US_ASCII).trim();
        }
    }

    private static String read(File f) {
        try (FileInputStream in = new FileInputStream(f)) {
            byte[] b = new byte[(int) Math.min(f.length(), 1 << 20)];
            int n = in.read(b);
            return new String(b, 0, Math.max(0, n), StandardCharsets.UTF_8);
        } catch (IOException e) {
            return "";
        }
    }

    private static void remove(File f) {
        File[] in = f.listFiles();
        if (in != null)
            for (File x : in)
                remove(x);
        f.delete();
    }

    private void unpack() throws IOException {
        String v = wanted();
        File mark = file("unpacked"), parts = file("parts"), fresh = file("parts.new");
        if (read(mark).equals(v) && parts.isDirectory())
            return;
        mark.delete();
        remove(fresh);
        long total;
        try (AssetFileDescriptor d = getAssets().openFd("parts.zip")) {
            total = Math.max(1, d.getLength());
        }
        if (getFilesDir().getUsableSpace() < 330L << 20)
            throw new IOException("Office Elite needs about 330 MB of free space on this phone. Free some space and open it again.");
        final long[] seen = {0};
        int shown = -1;
        String root = fresh.getCanonicalPath() + "/";
        try (InputStream raw = getAssets().open("parts.zip", android.content.res.AssetManager.ACCESS_STREAMING);
             ZipInputStream zip = new ZipInputStream(new BufferedInputStream(raw, 1 << 16) {
                 @Override public synchronized int read(byte[] b, int o, int l) throws IOException {
                     int n = super.read(b, o, l);
                     if (n > 0) seen[0] += n;
                     return n;
                 }
             })) {
            byte[] buf = new byte[1 << 16];
            for (ZipEntry e; (e = zip.getNextEntry()) != null; ) {
                File f = new File(fresh, e.getName());
                if (!f.getCanonicalPath().startsWith(root))
                    throw new IOException("bad name in the package");
                if (e.isDirectory())
                    continue;
                f.getParentFile().mkdirs();
                try (FileOutputStream o = new FileOutputStream(f)) {
                    for (int n; (n = zip.read(buf)) > 0; )
                        o.write(buf, 0, n);
                }
                if (e.getName().startsWith("runtime/bin/"))
                    f.setExecutable(true, true);
                final int p = (int) Math.min(99, seen[0] * 100 / total);
                if (p != shown) {
                    shown = p;
                    main.post(new Runnable() { @Override public void run() { if (listener != null) listener.progress(p); } });
                }
            }
        }
        remove(parts);
        if (!fresh.renameTo(parts))
            throw new IOException("The program could not be put in place.");
        try (FileOutputStream o = new FileOutputStream(mark)) {
            o.write(v.getBytes(StandardCharsets.US_ASCII));
        }
    }

    // ------------------------------------------------------------ start

    /** w, h: the first size of the screen; longest: its longest side in any position; storage: the phone's shared folder, or null */
    void start(final int w, final int h, final int longest, final int scale, final File storage, final String open) {
        if (state != STOPPED)
            return;
        state = STARTING;
        this.side = longest;
        this.scale = scale;
        width = w;
        height = h;
        new Thread(new Runnable() { @Override public void run() {
            try {
                unpack();
                launch(storage, open);
            } catch (final Throwable e) {
                stopAll();
                finished(-1, e instanceof IOException && e.getMessage() != null ? e.getMessage() : e.toString());
            }
        } }, "start").start();
    }

    private List<String> loader() {
        String parts = file("parts").getPath(), c = parts + "/runtime/c", lib = parts + "/runtime/lib";
        List<String> l = new ArrayList<>();
        Collections.addAll(l, getApplicationInfo().nativeLibraryDir + "/libloader.so", "--inhibit-cache", "--library-path", c + ":" + lib, "--preload", lib + "/libshim.so");
        return l;
    }

    private Process run(String log, Map<String, String> env, String program, String... args) throws IOException {
        List<String> cmd = loader();
        cmd.add(file("parts/runtime/bin/" + program).getPath());
        Collections.addAll(cmd, args);
        ProcessBuilder b = new ProcessBuilder(cmd).directory(file("run")).redirectErrorStream(true);
        b.environment().clear();
        b.environment().putAll(env);
        final Process p = b.start();
        final File to = file("run/" + log);
        to.delete();
        new Thread(new Runnable() { @Override public void run() {      // what it says goes to a small file, for the report when something fails
            byte[] m = new byte[4096];
            int room = 1 << 19;
            try (InputStream in = p.getInputStream(); FileOutputStream o = new FileOutputStream(to)) {
                for (int n; (n = in.read(m)) > 0; room -= n)
                    if (room > 0)
                        o.write(m, 0, n);
            } catch (IOException ignored) {
            }
        } }, log).start();
        synchronized (all) {
            all.add(p);
        }
        return p;
    }

    private static void write(File f, String s) throws IOException {
        f.getParentFile().mkdirs();
        try (FileOutputStream o = new FileOutputStream(f)) {
            o.write(s.getBytes(StandardCharsets.UTF_8));
        }
    }

    private static String quote(File f) {
        return android.net.Uri.fromFile(f).toString();
    }

    private void launch(File storage, String open) throws Exception {
        String files = getFilesDir().getPath(), run = files + "/run", parts = files + "/parts";
        File r = file("run");
        r.mkdirs();
        for (String n : new String[] {"X0", "screen", "app", "Xvfb_screen0"})
            new File(r, n).delete();
        for (String n : new String[] {"config", "state", "cache", "data"})
            file(n).mkdirs();
        // the phone's own folders, under a name that reads well in the Open and Save windows
        File home = file(storage != null ? "Phone" : "Private");
        if (storage != null) {
            home.delete();
            Os.symlink(storage.getPath(), home.getPath());
        } else
            home.mkdirs();
        File docs = new File(home, "Documents"), down = new File(home, "Download"), pics = new File(home, "Pictures");
        docs.mkdirs();
        write(file("config/user-dirs.dirs"), "XDG_DOCUMENTS_DIR=\"" + docs + "\"\nXDG_DOWNLOAD_DIR=\"" + down + "\"\nXDG_PICTURES_DIR=\"" + pics + "\"\n");
        write(file("config/gtk-3.0/bookmarks"), quote(docs) + " Documents\n" + quote(down) + " Downloads\n" + quote(pics) + " Pictures\n");

        Map<String, String> e = new java.util.HashMap<>();
        e.put("OE_SOCKET", run + "/X0");
        e.put("OE_KEYMAP", parts + "/runtime/share/us.xkm");
        run("display.log", e, "Xvfb", ":5", "-screen", "0", side + "x" + side + "x24", "-fbdir", run, "-nocursor", "-ac", "-nolisten", "tcp", "-terminate");
        e.clear();
        e.put("DISPLAY", "unix:" + run + "/X0");
        run("screen.log", e, "screen", run + "/screen");
        connectScreen(new File(r, "screen"), new File(r, "Xvfb_screen0"));

        StringBuilder l = new StringBuilder("[");
        for (String s : loader())
            l.append(l.length() > 1 ? "," : "").append(JSONObject.quote(s));
        e.put("OE_LOADER", l.append("]").toString());
        e.put("OE_PHONE", run);
        e.put("HOME", home.getPath());
        e.put("XDG_CONFIG_HOME", files + "/config");
        e.put("XDG_STATE_HOME", files + "/state");
        e.put("XDG_CACHE_HOME", files + "/cache");
        e.put("XDG_DATA_HOME", files + "/data");
        e.put("TMPDIR", files + "/cache");
        e.put("LANG", "C.UTF-8");
        e.put("LOCPATH", parts + "/runtime/c/locale");
        e.put("TZ", zone());
        e.put("GDK_SCALE", "" + scale);
        e.put("GTK_CSD", "1");
        e.put("NO_AT_BRIDGE", "1");
        e.put("GTK_IM_MODULE", "gtk-im-context-simple");
        e.put("PATH", "/system/bin");
        String[] args = open == null ? new String[] {"-I", parts + "/app/run.py"} : new String[] {"-I", parts + "/app/run.py", open};
        final Process p = run("app.log", e, "python3.12", args);
        new Thread(new Runnable() { @Override public void run() {
            int code = -1;
            try {
                code = p.waitFor();
            } catch (InterruptedException ignored) {
            }
            try {
                Thread.sleep(150);                         // its last words
            } catch (InterruptedException ignored) {
            }
            String log = read(file("run/app.log"));
            stopAll();
            finished(code, log.length() > 4000 ? log.substring(log.length() - 4000) : log);
        } }, "wait").start();
        connectApp(new File(r, "app"), p);
    }

    /** The phone's time zone in the form the C library reads without any files, with this year's daylight saving. */
    private static String zone() {
        TimeZone z = TimeZone.getDefault();
        int o = -z.getOffset(System.currentTimeMillis()) / 60000;
        return "<PHONE>" + (o < 0 ? "-" : "") + Math.abs(o) / 60 + ":" + String.format(java.util.Locale.ROOT, "%02d", Math.abs(o) % 60);
    }

    private static boolean over(Process p) {
        try {
            p.exitValue();
            return true;
        } catch (IllegalThreadStateException e) {
            return false;
        }
    }

    private LocalSocket connect(File path, Process alive, int seconds) throws IOException, InterruptedException {
        long end = System.currentTimeMillis() + seconds * 1000L;
        while (true) {
            LocalSocket s = new LocalSocket();
            try {
                s.connect(new LocalSocketAddress(path.getPath(), LocalSocketAddress.Namespace.FILESYSTEM));
                return s;
            } catch (IOException e) {
                s.close();
                boolean dead = alive != null && over(alive);
                if (dead || System.currentTimeMillis() > end)
                    throw new IOException("The program did not start.\n" + read(file("run/display.log")) + read(file("run/screen.log")) + read(file("run/app.log")));
                Thread.sleep(20);
            }
        }
    }

    private void connectScreen(File path, File memory) throws Exception {
        final LocalSocket s = connect(path, null, 20);
        try (RandomAccessFile f = new RandomAccessFile(memory, "r")) {
            ByteBuffer b = f.getChannel().map(FileChannel.MapMode.READ_ONLY, 0, f.length());
            b.order(ByteOrder.BIG_ENDIAN);
            int head = b.getInt(0) + b.getInt(19 * 4) * 12;
            stride = b.getInt(12 * 4) / 4;
            b.position(head);
            picture = b.slice().order(ByteOrder.LITTLE_ENDIAN).asIntBuffer();
        }
        screenOut = s.getOutputStream();
        send('S', width, height);
        new Thread(new Runnable() { @Override public void run() {
            byte[] m = new byte[20];
            ByteBuffer b = ByteBuffer.wrap(m).order(ByteOrder.LITTLE_ENDIAN);
            try (InputStream in = s.getInputStream()) {
                while (true) {
                    for (int n = 0, k; n < 20; n += k)
                        if ((k = in.read(m, n, 20 - n)) < 0)
                            return;
                    final int x = b.getInt(4), y = b.getInt(8), w = b.getInt(12), h = b.getInt(16);
                    Listener l = listener;
                    if (b.getInt(0) == 'S') {
                        width = x;
                        height = y;
                        if (l != null)
                            l.screenReady(x, y);
                    } else if (l != null)
                        l.changed(x, y, w, h);
                    else
                        send('A', 0, 0);
                }
            } catch (IOException ignored) {
            }
        } }, "screen").start();
    }

    private void connectApp(File path, Process p) throws Exception {
        final LocalSocket s = connect(path, p, 90);
        appOut = s.getOutputStream();
        state = RUNNING;
        synchronized (later) {
            for (JSONObject m : later)
                say(m);
            later.clear();
        }
        new Thread(new Runnable() { @Override public void run() {
            try (BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8))) {
                for (String line; (line = in.readLine()) != null; ) {
                    final JSONObject m = new JSONObject(line);
                    main.post(new Runnable() { @Override public void run() { if (listener != null) listener.message(m); } });
                }
            } catch (IOException | JSONException ignored) {
            }
        } }, "app").start();
    }

    // ------------------------------------------------------------ talking

    void send(final int what, final int a, final int b) {
        out.post(new Runnable() { @Override public void run() {
            byte[] m = new byte[12];
            ByteBuffer.wrap(m).order(ByteOrder.LITTLE_ENDIAN).putInt(what).putInt(a).putInt(b);
            try {
                if (screenOut != null)
                    screenOut.write(m);
            } catch (IOException ignored) {
            }
        } });
    }

    void say(final JSONObject m) {
        if (appOut == null) {
            synchronized (later) {
                later.add(m);
            }
            return;
        }
        out.post(new Runnable() { @Override public void run() {
            try {
                if (appOut != null)
                    appOut.write((m + "\n").getBytes(StandardCharsets.UTF_8));
            } catch (IOException ignored) {
            }
        } });
    }

    void say(Object... pairs) {
        JSONObject m = new JSONObject();
        try {
            for (int i = 0; i < pairs.length; i += 2)
                m.put((String) pairs[i], pairs[i + 1]);
        } catch (JSONException e) {
            return;
        }
        say(m);
    }

    // ------------------------------------------------------------ the end

    private void stopAll() {
        synchronized (all) {
            for (int i = all.size() - 1; i >= 0; i--)
                all.get(i).destroy();
            all.clear();
        }
        screenOut = appOut = null;
    }

    private void finished(final int code, final String log) {
        state = STOPPED;
        main.post(new Runnable() { @Override public void run() { if (listener != null) listener.ended(code, log); } });
    }

    static String about() {
        return Build.MANUFACTURER + " " + Build.MODEL + ", Android " + Build.VERSION.RELEASE + " (" + Build.VERSION.SDK_INT + "), " + Build.SUPPORTED_ABIS[0];
    }
}
