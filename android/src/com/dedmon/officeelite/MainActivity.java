package com.dedmon.officeelite;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Point;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.print.PageRange;
import android.print.PrintAttributes;
import android.print.PrintDocumentAdapter;
import android.print.PrintDocumentInfo;
import android.print.PrintManager;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;

/** The one window: the program's screen, and everything only the phone can do (keyboard, camera, printing, links, clipboard). */
public class MainActivity extends Activity implements Office.Listener {
    private static final int ASK = 1, CAMERA = 2, SETTINGS = 3;
    private Office office;
    private Screen screen;
    private LinearLayout wait;
    private TextView say;
    private ProgressBar bar;
    private String pending;                                // a file to open once the program runs
    private boolean asked, resized, typing;
    private String clip = "";

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        office = (Office) getApplication();
        FrameLayout root = new FrameLayout(this);
        screen = new Screen(this, office);
        root.addView(screen, -1, -1);
        root.addView(waiting(), -1, -1);
        setContentView(root);
        root.setBackgroundColor(0xffcfd2d3);
        root.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
            @Override public WindowInsets onApplyWindowInsets(View v, WindowInsets i) {
                int[] c = cutout(i);                       // newer Android draws the app under its bars, the camera hole and the keyboard
                v.setPadding(Math.max(i.getSystemWindowInsetLeft(), c[0]), Math.max(i.getSystemWindowInsetTop(), c[1]),
                    Math.max(i.getSystemWindowInsetRight(), c[2]), Math.max(i.getSystemWindowInsetBottom(), c[3]));
                return i.consumeSystemWindowInsets();
            }
        });
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(decor.getSystemUiVisibility() | View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | 0x10);      // dark symbols on both bars
        listenForBack();
        screen.addOnLayoutChangeListener(new View.OnLayoutChangeListener() {
            @Override public void onLayoutChange(View v, int l, int t, int r, int bo, int ol, int ot, int or, int ob) {
                if (r - l > 0 && bo - t > 0)
                    sized(r - l, bo - t);
            }
        });
        take(getIntent());
    }

    private static int[] cutout(WindowInsets i) {
        int[] r = new int[4];
        if (Build.VERSION.SDK_INT >= 28)
            try {
                Object c = WindowInsets.class.getMethod("getDisplayCutout").invoke(i);
                String[] side = {"Left", "Top", "Right", "Bottom"};
                for (int k = 0; c != null && k < 4; k++)
                    r[k] = (Integer) c.getClass().getMethod("getSafeInset" + side[k]).invoke(c);
            } catch (Exception ignored) {
            }
        return r;
    }

    /** Android 16 no longer calls onBackPressed; it wants to be told who listens. */
    private void listenForBack() {
        if (Build.VERSION.SDK_INT < 33)
            return;
        try {
            Class<?> call = Class.forName("android.window.OnBackInvokedCallback"), desk = Class.forName("android.window.OnBackInvokedDispatcher");
            Object me = Proxy.newProxyInstance(call.getClassLoader(), new Class<?>[] {call}, new InvocationHandler() {
                @Override public Object invoke(Object self, Method m, Object[] a) {
                    switch (m.getName()) {
                        case "onBackInvoked": onBackPressed(); return null;
                        case "hashCode": return System.identityHashCode(self);
                        case "equals": return self == a[0];
                        case "toString": return "back";
                        default: return null;
                    }
                }
            });
            desk.getMethod("registerOnBackInvokedCallback", int.class, call).invoke(Activity.class.getMethod("getOnBackInvokedDispatcher").invoke(this), 0, me);
        } catch (Exception e) {
            android.util.Log.w("OfficeElite", "back", e);
        }
    }

    private View waiting() {
        float d = getResources().getDisplayMetrics().density;
        wait = new LinearLayout(this);
        wait.setOrientation(LinearLayout.VERTICAL);
        wait.setGravity(Gravity.CENTER);
        wait.setBackgroundColor(0xffcfd2d3);
        ImageView logo = new ImageView(this);
        logo.setImageDrawable(getDrawable(R.drawable.logo));
        wait.addView(logo, (int) (112 * d), (int) (112 * d));
        TextView name = new TextView(this);
        name.setText(R.string.app_name);
        name.setTextSize(22);
        name.setTextColor(0xff232c30);
        name.setPadding(0, (int) (14 * d), 0, (int) (16 * d));
        wait.addView(name, -2, -2);
        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setIndeterminate(true);
        wait.addView(bar, (int) (220 * d), -2);
        say = new TextView(this);
        say.setTextColor(0xff46514f);
        say.setGravity(Gravity.CENTER);
        say.setPadding((int) (24 * d), (int) (10 * d), (int) (24 * d), 0);
        wait.addView(say, -2, -2);
        return wait;
    }

    // ------------------------------------------------------------ size and start

    private int[] fitted(int w, int h) {
        Point full = new Point();
        getWindowManager().getDefaultDisplay().getRealSize(full);
        int s = Math.min(full.x, full.y);
        float dp = s / getResources().getDisplayMetrics().density;
        float want = dp >= 600 ? dp : Math.max(500, Math.min(560, dp * 1.3f));       // how many of the program's own points fit across
        int k = Math.max(1, Math.round(s / want));
        float f = 1;
        if (Math.abs(s / (float) k / want - 1) > .13f) {   // no whole number fits well: draw a little larger and let the phone shrink it
            k = Math.max(1, (int) Math.ceil(s / want));
            f = want * k / s;
        }
        return new int[] {Math.round(w * f) & ~1, Math.round(h * f) & ~1, Math.round(Math.max(full.x, full.y) * f) + 8, k};
    }

    private int w, h;
    private final Runnable resize = new Runnable() { @Override public void run() {
        int[] z = fitted(w, h);
        office.send('S', z[0], z[1]);
    } };

    private void sized(int nw, int nh) {
        if (nw == w && nh == h)
            return;
        w = nw;
        h = nh;
        if (office.state == Office.STOPPED && !asked)
            office.main.post(new Runnable() { @Override public void run() {
                if (office.state == Office.STOPPED && !asked)
                    begin();
            } });
        else {
            office.main.removeCallbacks(resize);
            office.main.postDelayed(resize, resized ? 60 : 0);
            resized = true;
        }
    }

    /** May the app use the phone's shared folders freely? */
    private boolean allowed() {
        if (Build.VERSION.SDK_INT >= 30)
            try {
                return (Boolean) Environment.class.getMethod("isExternalStorageManager").invoke(null);
            } catch (Exception e) {
                return false;
            }
        return checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED;
    }

    /** The phone's shared storage; newer Android lets every app save in Documents and Download there, even without the permission. */
    private File storage() {
        return allowed() || Build.VERSION.SDK_INT >= 30 ? Environment.getExternalStorageDirectory() : null;
    }

    private void begin() {
        asked = true;
        if (allowed()) {
            launch();
        } else if (Build.VERSION.SDK_INT < 30) {
            say.setText("Allow access to files, so Office Elite can open and save in this phone's Documents and Downloads.");
            requestPermissions(new String[] {Manifest.permission.WRITE_EXTERNAL_STORAGE, Manifest.permission.READ_EXTERNAL_STORAGE}, ASK);
        } else if (getPreferences(MODE_PRIVATE).getBoolean("files-asked", false)) {
            launch();
        } else
            new AlertDialog.Builder(this).setTitle("Your files").setCancelable(false)
                .setMessage("To open and save documents anywhere on this phone, turn on \u201cAllow access to manage all files\u201d on the next page, then come back.\n\n"
                    + "Without it, Office Elite only sees files it made itself.")
                .setPositiveButton("Next", new DialogInterface.OnClickListener() { @Override public void onClick(DialogInterface d, int i) { settings(); } })
                .setNegativeButton("Not now", new DialogInterface.OnClickListener() { @Override public void onClick(DialogInterface d, int i) { answered(); } }).show();
    }

    private void settings() {
        for (Intent i : new Intent[] {new Intent("android.settings.MANAGE_APP_ALL_FILES_ACCESS_PERMISSION", Uri.parse("package:" + getPackageName())),
                new Intent("android.settings.MANAGE_ALL_FILES_ACCESS_PERMISSION")})
            try {
                startActivityForResult(i, SETTINGS);
                return;
            } catch (ActivityNotFoundException | SecurityException ignored) {
            }
        answered();
    }

    private void answered() {
        getPreferences(MODE_PRIVATE).edit().putBoolean("files-asked", true).apply();
        if (w > 0)
            launch();
        else
            asked = false;                                 // the window is only just back; its first layout starts the program
    }

    @Override public void onRequestPermissionsResult(int code, String[] p, int[] got) {
        if (p.length > 0)
            launch();
        else                                               // the question was interrupted, for example by turning the phone
            begin();
    }

    private void launch() {
        asked = true;
        say.setText("");
        bar.setIndeterminate(true);
        wait.setVisibility(View.VISIBLE);
        int[] z = fitted(w, h);
        String open = pending;
        pending = null;
        office.start(z[0], z[1], z[2], z[3], storage(), open);
    }

    @Override protected void onStart() {
        super.onStart();
        office.listener = this;
        if (office.state != Office.STOPPED && office.picture != null) {     // the program was still running
            screenReady(office.width, office.height);
            screen.changed(0, 0, office.width, office.height);
            if (office.state == Office.RUNNING)
                wait.setVisibility(View.GONE);
        }
    }

    @Override protected void onPause() {
        super.onPause();
        office.say("pause", 1);                            // the program writes its recovery copies now, in case the phone closes it
    }

    @Override protected void onDestroy() {
        if (office.listener == this)
            office.listener = null;
        super.onDestroy();
    }

    @Override public void onWindowFocusChanged(boolean has) {
        super.onWindowFocusChanged(has);
        if (!has || office.state != Office.RUNNING)
            return;
        ClipData c = ((ClipboardManager) getSystemService(CLIPBOARD_SERVICE)).getPrimaryClip();
        CharSequence t = c != null && c.getItemCount() > 0 ? c.getItemAt(0).getText() : null;
        if (t != null && t.length() < 200000 && !t.toString().equals(clip))
            office.say("clip", clip = t.toString());
    }

    @Override public void onBackPressed() {
        if (office.state == Office.RUNNING)
            office.say("back", 1);
        else
            moveTaskToBack(true);
    }

    // ------------------------------------------------------------ files from other apps

    @Override protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        take(i);
    }

    private void take(Intent i) {
        if (i == null || i.getAction() == null || i.getAction().equals(Intent.ACTION_MAIN))
            return;
        final Uri u = i.getAction().equals(Intent.ACTION_SEND) ? (Uri) i.getParcelableExtra(Intent.EXTRA_STREAM) : i.getData();
        if (u == null)
            return;
        String path = direct(u);
        if (path == null)
            path = copy(u);
        if (path == null)
            return;
        if (office.state == Office.STOPPED)
            pending = path;
        else
            office.say("open", path);
    }

    /** The file itself when it lies in the phone's shared folders, so that Save writes it back there. */
    private String direct(Uri u) {
        String p = null;
        String way = u.getPath() == null ? "" : u.getPath();
        try {
            if ("file".equals(u.getScheme()))
                p = u.getPath();
            else if ("com.sec.android.app.myfiles.FileProvider".equals(u.getAuthority()) && way.startsWith("/device_storage/"))
                p = Environment.getExternalStorageDirectory() + way.substring(15);
            else if ("media".equals(u.getAuthority()))
                try (Cursor c = getContentResolver().query(u, new String[] {"_data"}, null, null, null)) {
                    if (c != null && c.moveToFirst())
                        p = c.getString(0);
                }
            else if ("com.android.externalstorage.documents".equals(u.getAuthority())) {
                String id = DocumentsContract.getDocumentId(u);
                if (id.startsWith("primary:"))
                    p = Environment.getExternalStorageDirectory() + "/" + id.substring(8);
            }
        } catch (RuntimeException ignored) {
        }
        return p != null && !p.contains("..") && new File(p).canRead() ? p : null;
    }

    private String copy(Uri u) {
        String name = null;
        try (Cursor c = getContentResolver().query(u, new String[] {OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst())
                name = c.getString(0);
        } catch (RuntimeException ignored) {
        }
        if (name == null)
            name = u.getLastPathSegment() == null ? "File" : u.getLastPathSegment();
        name = name.replaceAll("[/\\\\\\x00-\\x1f]", "_");
        File dir = storage() != null ? new File(Environment.getExternalStorageDirectory(), "Documents/Office Elite") : new File(getFilesDir(), "received");
        if (!dir.isDirectory() && !dir.mkdirs())
            dir = new File(getFilesDir(), "received");
        dir.mkdirs();
        int dot = name.lastIndexOf('.');
        String stem = dot > 0 ? name.substring(0, dot) : name, end = dot > 0 ? name.substring(dot) : "";
        File f = new File(dir, name);
        for (int n = 2; f.exists(); n++)
            f = new File(dir, stem + " " + n + end);
        try (InputStream in = getContentResolver().openInputStream(u); OutputStream out = new FileOutputStream(f)) {
            if (in == null)
                throw new IOException("nothing there");
            byte[] b = new byte[1 << 16];
            for (int n; (n = in.read(b)) > 0; )
                out.write(b, 0, n);
            return f.getPath();
        } catch (IOException | SecurityException e) {
            f.delete();
            tell("That file could not be opened", String.valueOf(e.getMessage()));
            return null;
        }
    }

    // ------------------------------------------------------------ from the program

    @Override public void progress(int percent) {
        bar.setIndeterminate(false);
        bar.setProgress(percent);
        say.setText("Setting up, only this once: " + percent + "%");
        if (percent >= 99) {
            bar.setIndeterminate(true);
            say.setText("Starting\u2026");
        }
    }

    @Override public void screenReady(int nw, int nh) {
        screen.size(nw, nh);
    }

    @Override public void changed(int x, int y, int cw, int ch) {
        screen.changed(x, y, cw, ch);
    }

    @Override public void message(JSONObject m) {
        if (m.has("ready")) {
            android.util.Log.i("OfficeElite", "ready " + office.width + "x" + office.height);
            wait.setVisibility(View.GONE);
            screen.requestFocus();
            if (pending != null)
                office.say("open", pending);
            pending = null;
        } else if (m.has("kb"))
            keyboard(m.optInt("kb") == 1, m.optString("before"), m.optString("kind", "text"));
        else if (m.has("buzz"))
            screen.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS);
        else if (m.has("right"))
            screen.rightClick();
        else if (m.has("camera"))
            camera();
        else if (m.has("print"))
            print(new File(m.optString("print")), m.optString("title", "Office Elite"));
        else if (m.has("web"))
            web(m.optString("web"));
        else if (m.has("clip")) {
            clip = m.optString("clip");
            ((ClipboardManager) getSystemService(CLIPBOARD_SERVICE)).setPrimaryClip(ClipData.newPlainText("Office Elite", clip));
        } else if (m.has("home"))
            moveTaskToBack(true);
    }

    @Override public void ended(int code, final String log) {
        keyboard(false, "", "text");
        if (code == 0) {
            finishAndRemoveTask();
            return;
        }
        wait.setVisibility(View.VISIBLE);
        bar.setVisibility(View.INVISIBLE);
        say.setText("Office Elite stopped. Unsaved work is offered again when it opens.");
        if (isFinishing() || isDestroyed())
            return;
        android.util.Log.e("OfficeElite", "stopped " + code + " " + log);
        final String report = "Office Elite for Android, code " + code + "\n" + Office.about() + "\n\n" + log;
        TextView t = new TextView(this);
        t.setText(report);
        t.setTextSize(11);
        t.setTextIsSelectable(true);
        int p = (int) (20 * getResources().getDisplayMetrics().density);
        t.setPadding(p, p / 2, p, 0);
        android.widget.ScrollView s = new android.widget.ScrollView(this);
        s.addView(t);
        new AlertDialog.Builder(this).setTitle("Office Elite stopped").setView(s).setCancelable(false)
            .setPositiveButton("Open again", new DialogInterface.OnClickListener() { @Override public void onClick(DialogInterface d, int i) { bar.setVisibility(View.VISIBLE); launch(); } })
            .setNeutralButton("Copy report", new DialogInterface.OnClickListener() { @Override public void onClick(DialogInterface d, int i) { 
                ((ClipboardManager) getSystemService(CLIPBOARD_SERVICE)).setPrimaryClip(ClipData.newPlainText("report", report));
                finishAndRemoveTask();
             } }).setNegativeButton("Close", new DialogInterface.OnClickListener() { @Override public void onClick(DialogInterface d, int i) { finishAndRemoveTask(); } }).show();
    }

    private void tell(String title, String text) {
        new AlertDialog.Builder(this).setTitle(title).setMessage(text).setPositiveButton("Close", null).show();
    }

    private void keyboard(boolean on, String before, String kind) {
        InputMethodManager m = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        screen.before(before, kind);
        if (on) {
            screen.requestFocus();
            m.restartInput(screen);
            m.showSoftInput(screen, 0);
        } else if (typing)
            m.hideSoftInputFromWindow(screen.getWindowToken(), 0);
        typing = on;
    }

    // ------------------------------------------------------------ camera

    private void camera() {
        File f = Files.photo(this);
        f.delete();
        Intent i = new Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, Files.PHOTO);
        i.setClipData(ClipData.newRawUri(null, Files.PHOTO));
        i.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivityForResult(i, CAMERA);
        } catch (ActivityNotFoundException | SecurityException e) {
            office.say("photo", "");
            tell("No camera app was found", "Take the photo another way, then use Add Photos in the Scan window.");
        }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (code == SETTINGS && office.state == Office.STOPPED)
            answered();
        if (code != CAMERA)
            return;
        File f = Files.photo(this);
        office.say("photo", result == RESULT_OK && f.length() > 0 ? f.getPath() : "");
    }

    // ------------------------------------------------------------ links and printing

    private void web(String url) {
        Uri u = Uri.parse(url);
        String s = String.valueOf(u.getScheme()).toLowerCase(java.util.Locale.ROOT);
        if (!s.equals("http") && !s.equals("https") && !s.equals("mailto"))
            return;
        try {
            startActivity(new Intent(s.equals("mailto") ? Intent.ACTION_SENDTO : Intent.ACTION_VIEW, u));
        } catch (ActivityNotFoundException e) {
            tell("No app opens this link", url);
        }
    }

    private void print(final File pdf, final String title) {
        ((PrintManager) getSystemService(PRINT_SERVICE)).print(title, new PrintDocumentAdapter() {
            @Override public void onLayout(PrintAttributes a, PrintAttributes b, CancellationSignal c, LayoutResultCallback done, Bundle x) {
                if (c.isCanceled())
                    done.onLayoutCancelled();
                else
                    done.onLayoutFinished(new PrintDocumentInfo.Builder(title.replaceAll("\\.\\w{1,5}$", "") + ".pdf").setContentType(PrintDocumentInfo.CONTENT_TYPE_DOCUMENT).build(), !b.equals(a));
            }

            @Override public void onWrite(PageRange[] pages, ParcelFileDescriptor to, CancellationSignal c, WriteResultCallback done) {
                try (InputStream in = new FileInputStream(pdf); OutputStream out = new FileOutputStream(to.getFileDescriptor())) {
                    byte[] b = new byte[1 << 16];
                    for (int n; (n = in.read(b)) > 0; )
                        out.write(b, 0, n);
                    done.onWriteFinished(new PageRange[] {PageRange.ALL_PAGES});
                } catch (IOException e) {
                    done.onWriteFailed(e.getMessage());
                }
            }
        }, null);
    }
}
