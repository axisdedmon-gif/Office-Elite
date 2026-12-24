package com.dedmon.officeelite;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.text.InputType;
import android.text.TextUtils;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;

import java.nio.IntBuffer;

/** Shows the program's screen and passes on fingers, mouse and keys. */
@SuppressLint("ViewConstructor")
public class Screen extends View {
    private static final int TILE = 256;
    private final Office office;
    private Bitmap[] tiles = new Bitmap[0];
    private int w, h;                                      // of the picture, in the program's pixels
    private int[] block = new int[0];
    private boolean answer;
    private final Paint paint = new Paint();
    private final Rect from = new Rect(), to = new Rect();
    private String kind = "text";
    private final StringBuilder typed = new StringBuilder();   // what stands before the caret, as far as the keyboard needs to know
    private int composing;                                 // how many of the last typed letters are still being suggested on
    private boolean down, two, mouse;
    private float cx, cy, spread;
    private int atX, atY;
    private int buttons;

    Screen(Context c, Office o) {
        super(c);
        office = o;
        setFocusable(true);
        setFocusableInTouchMode(true);
        setDefaultFocusHighlightOff();
    }

    private void setDefaultFocusHighlightOff() {
        try {
            View.class.getMethod("setDefaultFocusHighlightEnabled", boolean.class).invoke(this, false);
        } catch (Exception ignored) {                      // older Android has none
        }
    }

    // ------------------------------------------------------------ the picture

    /** On the reader's thread: the screen has a new size. */
    synchronized void size(int nw, int nh) {
        w = nw;
        h = nh;
        tiles = new Bitmap[(h + TILE - 1) / TILE];
        for (int i = 0; i < tiles.length; i++) {
            tiles[i] = Bitmap.createBitmap(w, Math.min(TILE, h - i * TILE), Bitmap.Config.ARGB_8888);
            tiles[i].eraseColor(0xffb4babd);
        }
        postInvalidate();
    }

    /** On the reader's thread: this part changed. Copies it from the program's memory. */
    synchronized void changed(int x, int y, int cw, int ch) {
        IntBuffer p = office.picture;
        cw = Math.min(cw, w - x);
        ch = Math.min(ch, h - y);
        if (p == null || cw <= 0 || ch <= 0 || tiles.length == 0) {
            office.send('A', 0, 0);
            return;
        }
        for (int t = y / TILE; t <= (y + ch - 1) / TILE; t++) {
            int top = Math.max(y, t * TILE), rows = Math.min(y + ch, (t + 1) * TILE) - top;
            if (block.length < cw * rows)
                block = new int[cw * rows];
            for (int r = 0; r < rows; r++) {
                p.position((top + r) * office.stride + x);
                p.get(block, r * cw, cw);
            }
            for (int i = cw * rows - 1; i >= 0; i--)
                block[i] |= 0xff000000;
            tiles[t].setPixels(block, 0, cw, x, top - t * TILE, cw, rows);
        }
        answer = true;
        postInvalidateOnAnimation();
    }

    @Override protected synchronized void onDraw(Canvas c) {
        if (w == 0 || h == 0)
            return;
        float k = scale();
        paint.setFilterBitmap(Math.abs(k - 1) > .002f);
        for (int i = 0; i < tiles.length; i++) {
            from.set(0, 0, w, tiles[i].getHeight());
            to.set(0, Math.round(i * TILE * k), Math.round(w * k), Math.round((i * TILE + tiles[i].getHeight()) * k));
            c.drawBitmap(tiles[i], from, to, paint);
        }
        if (answer) {
            answer = false;
            office.send('A', 0, 0);
        }
    }

    private float scale() {
        return w == 0 ? 1 : getWidth() / (float) w;
    }

    private int px(float x) {
        return Math.max(0, Math.min(w - 1, Math.round(x / scale())));
    }

    private int py(float y) {
        return Math.max(0, Math.min(h - 1, Math.round(y / scale())));
    }

    // ------------------------------------------------------------ fingers and mouse

    private final Runnable leave = new Runnable() {
        @Override public void run() {                      // no mouse arrow stays behind to light up buttons
            if (!down && !mouse)
                office.send('M', 0, h - 1);
        }
    };

    private void setMouse(boolean on) {
        if (mouse != on) {
            mouse = on;
            office.say("mouse", on ? 1 : 0);
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    @Override public boolean onTouchEvent(MotionEvent e) {
        if (e.isFromSource(InputDevice.SOURCE_MOUSE))
            return mouseEvent(e);
        setMouse(false);
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                removeCallbacks(leave);
                requestFocus();
                two = false;
                down = true;
                atX = px(e.getX());
                atY = py(e.getY());
                office.send('M', atX, atY);
                office.send('B', 1, 1);
                break;
            case MotionEvent.ACTION_POINTER_DOWN:
                if (e.getPointerCount() == 2 && !two) {
                    two = true;
                    middle(e);
                    spread = apart(e);
                    office.say("pinch", "begin", "x", px(cx), "y", py(cy));
                    if (down) {
                        down = false;
                        postDelayed(new Runnable() { @Override public void run() { office.send('B', 1, 0); } }, 70);     // after the program has heard about the second finger
                    }
                }
                break;
            case MotionEvent.ACTION_MOVE:
                if (two && e.getPointerCount() >= 2) {
                    middle(e);
                    office.say("pinch", "move", "x", px(cx), "y", py(cy), "k", apart(e) / Math.max(1f, spread));
                } else if (down) {
                    int x = px(e.getX()), y = py(e.getY());
                    if (x != atX || y != atY)
                        office.send('M', atX = x, atY = y);
                }
                break;
            case MotionEvent.ACTION_POINTER_UP:
                if (two && e.getPointerCount() == 2)
                    office.say("pinch", "end");
                break;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                if (down)
                    office.send('B', 1, 0);
                down = false;
                two = false;
                postDelayed(leave, 150);
                break;
        }
        return true;
    }

    private void middle(MotionEvent e) {
        cx = (e.getX(0) + e.getX(1)) / 2;
        cy = (e.getY(0) + e.getY(1)) / 2;
    }

    private float apart(MotionEvent e) {
        return (float) Math.hypot(e.getX(0) - e.getX(1), e.getY(0) - e.getY(1));
    }

    private boolean mouseEvent(MotionEvent e) {
        setMouse(true);
        office.send('M', px(e.getX()), py(e.getY()));
        int now = e.getButtonState();
        if (e.getActionMasked() == MotionEvent.ACTION_DOWN && now == 0)
            now = MotionEvent.BUTTON_PRIMARY;
        int[][] map = {{MotionEvent.BUTTON_PRIMARY, 1}, {MotionEvent.BUTTON_TERTIARY, 2}, {MotionEvent.BUTTON_SECONDARY, 3}};
        for (int[] m : map)
            if ((now & m[0]) != (buttons & m[0]))
                office.send('B', m[1], (now & m[0]) != 0 ? 1 : 0);
        buttons = now;
        return true;
    }

    @Override public boolean onGenericMotionEvent(MotionEvent e) {
        if (!e.isFromSource(InputDevice.SOURCE_CLASS_POINTER))
            return super.onGenericMotionEvent(e);
        if (e.getActionMasked() == MotionEvent.ACTION_SCROLL) {
            setMouse(true);
            float v = e.getAxisValue(MotionEvent.AXIS_VSCROLL), s = e.getAxisValue(MotionEvent.AXIS_HSCROLL);
            int b = v > 0 ? 4 : v < 0 ? 5 : s < 0 ? 6 : 7;
            for (int i = Math.max(1, Math.round(Math.abs(v != 0 ? v : s))); i > 0; i--) {
                office.send('B', b, 1);
                office.send('B', b, 0);
            }
            return true;
        }
        return mouseEvent(e);
    }

    void rightClick() {
        removeCallbacks(leave);
        office.send('M', atX, atY);
        office.send('B', 3, 1);
        office.send('B', 3, 0);
        postDelayed(leave, 400);
    }

    // ------------------------------------------------------------ typing

    void before(String text, String kind) {
        typed.setLength(0);
        typed.append(text);
        composing = 0;
        this.kind = kind;
    }

    private void key(String name, int times, int mods) {
        if (times > 0)
            office.say("key", name, "n", times, "mods", mods);
    }

    /** Replaces the last `old` letters with this text, sending only what differs. */
    private void put(int old, CharSequence text) {
        String was = typed.substring(Math.max(0, typed.length() - old)), now = text.toString();
        int same = 0;
        while (same < was.length() && same < now.length() && was.charAt(same) == now.charAt(same))
            same++;
        if (same > 0 && same < was.length() && Character.isLowSurrogate(was.charAt(same)))
            same--;
        String gone = was.substring(same), fresh = now.substring(same);
        key("BackSpace", gone.codePointCount(0, gone.length()), 0);
        if (!fresh.isEmpty())
            office.say("text", fresh);
        typed.setLength(typed.length() - was.length());
        typed.append(now);
        if (typed.length() > 400)
            typed.delete(0, typed.length() - 200);
    }

    @Override public boolean onCheckIsTextEditor() {
        return true;
    }

    @Override public InputConnection onCreateInputConnection(EditorInfo info) {
        info.inputType = kind.equals("password") ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD
                : kind.equals("number") ? InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL | InputType.TYPE_NUMBER_FLAG_SIGNED
                : InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES | InputType.TYPE_TEXT_FLAG_AUTO_CORRECT | InputType.TYPE_TEXT_FLAG_MULTI_LINE;
        info.imeOptions = EditorInfo.IME_FLAG_NO_FULLSCREEN | EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_ACTION_NONE;
        info.initialSelStart = info.initialSelEnd = typed.length();
        info.initialCapsMode = TextUtils.getCapsMode(typed, typed.length(), info.inputType);
        return new BaseInputConnection(this, true) {
            @Override public CharSequence getTextBeforeCursor(int n, int flags) {
                return typed.substring(Math.max(0, typed.length() - n));
            }

            @Override public CharSequence getTextAfterCursor(int n, int flags) {
                return "";
            }

            @Override public CharSequence getSelectedText(int flags) {
                return null;
            }

            @Override public int getCursorCapsMode(int modes) {
                return TextUtils.getCapsMode(typed, typed.length(), modes);
            }

            @Override public boolean setComposingText(CharSequence t, int cursor) {
                put(composing, t);
                composing = t.length();
                return true;
            }

            @Override public boolean setComposingRegion(int start, int end) {
                if (end == typed.length() && start >= 0 && start <= end)
                    composing = end - start;
                return true;
            }

            @Override public boolean finishComposingText() {
                composing = 0;
                return true;
            }

            @Override public boolean commitText(CharSequence t, int cursor) {
                put(composing, t);
                composing = 0;
                return true;
            }

            @Override public boolean deleteSurroundingText(int before, int after) {
                int n = Math.min(before, typed.length());
                String gone = typed.substring(typed.length() - n);
                key("BackSpace", Math.max(before > 0 ? 1 : 0, gone.codePointCount(0, gone.length())), 0);
                key("Delete", after, 0);
                typed.setLength(typed.length() - n);
                composing = Math.max(0, composing - n);
                return true;
            }

            @Override public boolean performEditorAction(int action) {
                key("Return", 1, 0);
                return true;
            }

            @Override public boolean sendKeyEvent(KeyEvent e) {
                if (e.getAction() == KeyEvent.ACTION_DOWN)
                    hardKey(e);
                return true;
            }
        };
    }

    private static final Object[][] KEYS = {
        {KeyEvent.KEYCODE_DEL, "BackSpace"}, {KeyEvent.KEYCODE_FORWARD_DEL, "Delete"}, {KeyEvent.KEYCODE_ENTER, "Return"}, {KeyEvent.KEYCODE_NUMPAD_ENTER, "Return"},
        {KeyEvent.KEYCODE_TAB, "Tab"}, {KeyEvent.KEYCODE_ESCAPE, "Escape"}, {KeyEvent.KEYCODE_DPAD_LEFT, "Left"}, {KeyEvent.KEYCODE_DPAD_RIGHT, "Right"},
        {KeyEvent.KEYCODE_DPAD_UP, "Up"}, {KeyEvent.KEYCODE_DPAD_DOWN, "Down"}, {KeyEvent.KEYCODE_MOVE_HOME, "Home"}, {KeyEvent.KEYCODE_MOVE_END, "End"},
        {KeyEvent.KEYCODE_PAGE_UP, "Page_Up"}, {KeyEvent.KEYCODE_PAGE_DOWN, "Page_Down"}, {KeyEvent.KEYCODE_INSERT, "Insert"}, {KeyEvent.KEYCODE_MENU, "Menu"},
        {KeyEvent.KEYCODE_F1, "F1"}, {KeyEvent.KEYCODE_F2, "F2"}, {KeyEvent.KEYCODE_F3, "F3"}, {KeyEvent.KEYCODE_F4, "F4"}, {KeyEvent.KEYCODE_F5, "F5"},
        {KeyEvent.KEYCODE_F11, "F11"}, {KeyEvent.KEYCODE_F12, "F12"}, {KeyEvent.KEYCODE_SPACE, "space"}};

    /** A key of a real keyboard, or one that the phone's keyboard sends as such. */
    boolean hardKey(KeyEvent e) {
        int mods = (e.isShiftPressed() ? 1 : 0) | (e.isCtrlPressed() ? 4 : 0) | (e.isAltPressed() ? 8 : 0);
        composing = 0;
        for (Object[] k : KEYS)
            if ((Integer) k[0] == e.getKeyCode()) {
                if (e.getKeyCode() == KeyEvent.KEYCODE_DEL && typed.length() > 0)
                    typed.setLength(typed.length() - 1);
                key((String) k[1], 1, mods);
                return true;
            }
        int u = e.getUnicodeChar(e.getMetaState() & ~(KeyEvent.META_CTRL_MASK | KeyEvent.META_ALT_LEFT_ON));
        if (u == 0 || (u & 0x80000000) != 0)
            return false;
        String s = new String(Character.toChars(u));
        typed.append(s);
        if ((mods & 12) != 0 && s.length() == 1)
            key(s, 1, mods);
        else
            office.say("text", s);
        return true;
    }

    @Override public boolean onKeyDown(int code, KeyEvent e) {
        return code != KeyEvent.KEYCODE_BACK && hardKey(e) || super.onKeyDown(code, e);
    }
}
