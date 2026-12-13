package com.autotube.phone;

import android.app.Activity;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Base64;

/**
 * The AutoTube phone app: one screen showing the app's web page (assets/index.html, or a newer copy the PC sent),
 * plus what the page can't do itself: open and seal messages with the key built into the app (assets/pair.json),
 * install new screens, colour the system bars and open links in other apps.
 */
public class MainActivity extends Activity {
    static final String BASE = "https://app.autotube.invalid/";  // the page's origin (keeps its saved data)
    private final Handler main = new Handler(Looper.getMainLooper());
    private WebView web;
    private Box box;
    private JSONObject pair;
    private String uiVersion = "";
    private boolean downloaded;
    private volatile boolean healthy;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        try {
            pair = new JSONObject(asset("pair.json"));
            box = new Box(Base64.getDecoder().decode(pair.getString("key")));
        } catch (Exception e) {
            throw new RuntimeException("The app's key is missing: build it again on the PC", e);
        }
        boolean dark = dark();
        bars(dark ? "#1A1110" : "#FFF8F6", dark ? "#271D1C" : "#FCEAE7", dark);
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor(dark ? "#1A1110" : "#FFF8F6"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "Native");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                openUrl(request.getUrl().toString());  // links open in YouTube, the browser...
                return true;
            }
        });
        setContentView(web);
        load();
    }

    /** The newest screens: the PC's latest copy if it works, else the ones built into the app. */
    void load() {
        healthy = false;
        final File ui = new File(getFilesDir(), "ui.html");
        final File ver = new File(getFilesDir(), "ui.version");
        File seen = new File(getFilesDir(), "bundled.version");
        String bundled = asset("ui_version.txt").trim();
        if (!bundled.equals(read(seen).trim())) {  // a reinstalled app starts from its own screens
            ui.delete();
            ver.delete();
            write(seen, bundled);
        }
        String html = ui.exists() ? read(ui) : "";
        downloaded = !html.isEmpty();
        if (downloaded) {
            uiVersion = read(ver).trim();
        } else {
            html = asset("index.html");
            uiVersion = bundled;
        }
        web.loadDataWithBaseURL(BASE, html, "text/html", "utf-8", null);
        if (downloaded) {
            main.postDelayed(new Runnable() {
                @Override
                public void run() {
                    if (!healthy) {  // the new screens didn't start: back to the built-in ones
                        ui.delete();
                        ver.delete();
                        load();
                    }
                }
            }, 15000);
        }
    }

    boolean dark() {
        return (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
    }

    @SuppressWarnings("deprecation")
    void bars(String status, String nav, boolean dark) {
        try {
            Window w = getWindow();
            w.setStatusBarColor(Color.parseColor(status));
            w.setNavigationBarColor(Color.parseColor(nav));
            int flags = w.getDecorView().getSystemUiVisibility();
            int light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            w.getDecorView().setSystemUiVisibility(dark ? flags & ~light : flags | light);
        } catch (Exception ignored) {
        }
    }

    void openUrl(String url) {
        if (url == null || !(url.startsWith("https://") || url.startsWith("http://"))) {
            return;
        }
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception ignored) {
        }
    }

    String asset(String name) {
        try (InputStream in = getAssets().open(name)) {
            return readAll(in);
        } catch (Exception e) {
            return "";
        }
    }

    static String read(File f) {
        try (InputStream in = new FileInputStream(f)) {
            return readAll(in);
        } catch (Exception e) {
            return "";
        }
    }

    static String readAll(InputStream in) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        for (int n; (n = in.read(buf)) > 0; ) {
            out.write(buf, 0, n);
        }
        return new String(out.toByteArray(), StandardCharsets.UTF_8);
    }

    static boolean write(File f, String text) {
        File part = new File(f.getPath() + ".part");
        try (FileOutputStream out = new FileOutputStream(part)) {
            out.write(text.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            return false;
        }
        return part.renameTo(f);
    }

    @Override
    public void onBackPressed() {
        web.evaluateJavascript("window.onBack ? onBack() : false", value -> {
            if (!"true".equals(value)) {
                leave();
            }
        });
    }

    void leave() {
        super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
            web.resumeTimers();
            web.evaluateJavascript("window.onAppResume && onAppResume()", null);
        }
    }

    @Override
    protected void onPause() {
        if (web != null) {
            web.onPause();
            web.pauseTimers();
        }
        super.onPause();
    }

    /** What the page calls as window.Native. */
    class Bridge {
        @JavascriptInterface
        public String config() {
            try {
                JSONObject o = new JSONObject();
                o.put("server", pair.optString("server", "https://ntfy.sh"));
                o.put("out", pair.getString("out"));
                o.put("cmd", pair.getString("cmd"));
                o.put("ui", pair.getString("ui"));
                o.put("uiVersion", uiVersion);
                o.put("app", pair.optString("app", ""));
                return o.toString();
            } catch (Exception e) {
                return "{}";
            }
        }

        @JavascriptInterface
        public String open(String kind, String data) {
            return box.open(kind, data);
        }

        @JavascriptInterface
        public String seal(String kind, String json) {
            try {
                return box.seal(kind, json);
            } catch (Exception e) {
                return "";
            }
        }

        /** New screens from the PC: kept only if they are sealed with our key and are the version expected. */
        @JavascriptInterface
        public String installUi(String data, String expected) {
            try {
                JSONObject o = new JSONObject(box.open("ui", data));
                String v = o.getString("v");
                if (!v.equals(expected)) {
                    return "";
                }
                boolean ok = write(new File(getFilesDir(), "ui.html"), o.getString("html"))
                        && write(new File(getFilesDir(), "ui.version"), v);
                return ok ? v : "";
            } catch (Exception e) {
                return "";
            }
        }

        @JavascriptInterface
        public void reload() {
            main.post(MainActivity.this::load);
        }

        @JavascriptInterface
        public void ready() {
            healthy = true;
        }

        @JavascriptInterface
        public boolean isDark() {
            return dark();
        }

        @JavascriptInterface
        public void setBars(final String status, final String nav, final boolean dark) {
            main.post(() -> bars(status, nav, dark));
        }

        @JavascriptInterface
        public void openUrl(final String url) {
            main.post(() -> MainActivity.this.openUrl(url));
        }
    }
}
