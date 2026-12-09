package uz.xomashyo.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.MediaStore;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Xomashyo nazorat tizimi uchun Android ilova.
 * Serverdagi veb-ilovani (ishchi / xo'jayin paneli) ichida ochadi; oflayn navbat, GPS va kamera ishlaydi.
 */
public class MainActivity extends Activity {
    private static final int REQ_FILE = 1, REQ_LOCATION = 2, REQ_START = 3;
    private static final String PREFS = "xomashyo", KEY_URL = "server_url", KEY_MODE = "mode";
    // Sinov rejimi: sahifalar APK ichidan (assets) beriladi, /api so'rovlarini demo-api.js telefonning o'zida bajaradi
    private static final String DEMO_HOST = "xomashyo.demo", DEMO_URL = "https://" + DEMO_HOST + "/";
    private static final int MATCH = ViewGroup.LayoutParams.MATCH_PARENT, WRAP = ViewGroup.LayoutParams.WRAP_CONTENT;

    private WebView web;
    private ProgressBar progress;
    private ValueCallback<Uri[]> fileCallback;
    private Uri cameraUri;
    private GeolocationPermissions.Callback geoCallback;
    private String geoOrigin;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout root = new FrameLayout(this);
        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(MATCH, MATCH));
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(MATCH, dp(4));
        lp.gravity = Gravity.TOP;
        root.addView(progress, lp);
        setContentView(root);

        setupWebView();
        askStartPermissions();

        web.loadUrl(startUrl());     // server so'ralmaydi: standart holatda sinov rejimi ochiladi
    }

    private boolean isDemo() {
        return serverUrl() == null || !"server".equals(getSharedPreferences(PREFS, MODE_PRIVATE).getString(KEY_MODE, "demo"));
    }

    private String startUrl() {
        return isDemo() ? DEMO_URL : serverUrl() + "/";
    }

    private void setDemo(boolean demo) {
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_MODE, demo ? "demo" : "server").apply();
        web.clearHistory();
        web.loadUrl(startUrl());
    }

    private WebResourceResponse demoAsset(Uri u) {
        String path = u.getPath();
        if (path == null || path.equals("/") || path.isEmpty()) path = "/index.html";
        String name = path.substring(1);
        String mime = name.endsWith(".html") ? "text/html" : name.endsWith(".js") ? "application/javascript"
                : name.endsWith(".css") ? "text/css" : name.endsWith(".json") ? "application/json"
                : name.endsWith(".svg") ? "image/svg+xml" : name.endsWith(".png") ? "image/png" : "application/octet-stream";
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-cache");
        try (InputStream in = getAssets().open(name)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            byte[] data = out.toByteArray();
            if (mime.equals("text/html")) {   // har bir sahifaga sinov API sini birinchi bo'lib ulaymiz
                String html = new String(data, StandardCharsets.UTF_8).replaceFirst("<head>", "<head><script src=\"/demo-api.js\"></script>");
                data = html.getBytes(StandardCharsets.UTF_8);
            }
            return new WebResourceResponse(mime, "utf-8", 200, "OK", headers, new ByteArrayInputStream(data));
        } catch (Exception e) {
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", headers,
                    new ByteArrayInputStream("Topilmadi".getBytes(StandardCharsets.UTF_8)));
        }
    }

    // ------------------------------------------------------------------ WebView sozlamalari
    private void setupWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);          // localStorage (token, holat)
        s.setDatabaseEnabled(true);            // IndexedDB (oflayn navbat)
        s.setGeolocationEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(true);
        s.setUserAgentString(s.getUserAgentString() + " XomashyoApp/1.1");
        CookieManager.getInstance().setAcceptCookie(true);
        web.addJavascriptInterface(new Bridge(), "XomashyoApp");

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri u = request.getUrl();
                if (isOwnServer(u)) return false;              // o'z saytimiz — ilova ichida
                openExternal(u);                                // Google Maps va boshqalar — tashqi ilovada
                return true;
            }

            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri u = request.getUrl();
                if (DEMO_HOST.equalsIgnoreCase(u.getHost())) return demoAsset(u);
                if (isDemo() && "telegram.org".equalsIgnoreCase(u.getHost()))   // internetsiz ham tez ochilsin
                    return new WebResourceResponse("application/javascript", "utf-8", new ByteArrayInputStream(new byte[0]));
                return null;
            }

            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                progress.setVisibility(View.VISIBLE);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                progress.setVisibility(View.GONE);
                CookieManager.getInstance().flush();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame() && !isDemo()) showError(String.valueOf(error.getDescription()));
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int p) {
                progress.setProgress(p);
                progress.setVisibility(p < 100 ? View.VISIBLE : View.GONE);
            }

            @Override
            public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback callback) {
                if (hasLocation()) {
                    callback.invoke(origin, true, false);
                } else {
                    geoOrigin = origin;
                    geoCallback = callback;
                    requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION}, REQ_LOCATION);
                }
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = callback;
                Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
                pick.addCategory(Intent.CATEGORY_OPENABLE);
                pick.setType("image/*");
                List<Intent> extra = new ArrayList<>();
                Intent cam = cameraIntent();
                if (cam != null) extra.add(cam);
                Intent chooser = Intent.createChooser(pick, "Rasm tanlang");
                chooser.putExtra(Intent.EXTRA_INITIAL_INTENTS, extra.toArray(new Intent[0]));
                try {
                    startActivityForResult(chooser, REQ_FILE);
                } catch (ActivityNotFoundException e) {
                    fileCallback = null;
                    callback.onReceiveValue(null);
                }
                return true;
            }
        });
    }

    // ------------------------------------------------------------------ kamera
    private Intent cameraIntent() {
        Intent i = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
        if (i.resolveActivity(getPackageManager()) == null) return null;
        if (Build.VERSION.SDK_INT < 29 && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED)
            return null;
        ContentValues cv = new ContentValues();
        cv.put(MediaStore.Images.Media.DISPLAY_NAME, "xomashyo_" + System.currentTimeMillis() + ".jpg");
        cv.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
        if (Build.VERSION.SDK_INT >= 29) cv.put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/Xomashyo");
        try {
            cameraUri = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cv);
        } catch (Exception e) {
            cameraUri = null;
        }
        if (cameraUri == null) return null;
        i.putExtra(MediaStore.EXTRA_OUTPUT, cameraUri);
        i.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        return i;
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE || fileCallback == null) return;
        Uri[] result = null;
        if (resultCode == RESULT_OK) {
            if (data != null && data.getData() != null) result = new Uri[]{data.getData()};
            else if (cameraUri != null) result = new Uri[]{cameraUri};
        }
        // kamera uchun ochilgan bo'sh joy ishlatilmagan bo'lsa — o'chiramiz
        if (cameraUri != null && (result == null || !cameraUri.equals(result[0]))) {
            try { getContentResolver().delete(cameraUri, null, null); } catch (Exception ignored) { }
        }
        fileCallback.onReceiveValue(result);
        fileCallback = null;
        cameraUri = null;
    }

    // ------------------------------------------------------------------ ruxsatlar
    private boolean hasLocation() {
        return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private void askStartPermissions() {
        List<String> need = new ArrayList<>();
        if (!hasLocation()) {
            need.add(Manifest.permission.ACCESS_FINE_LOCATION);
            need.add(Manifest.permission.ACCESS_COARSE_LOCATION);
        }
        if (Build.VERSION.SDK_INT < 29 && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED)
            need.add(Manifest.permission.WRITE_EXTERNAL_STORAGE);
        if (!need.isEmpty()) requestPermissions(need.toArray(new String[0]), REQ_START);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (geoCallback != null && (requestCode == REQ_LOCATION || requestCode == REQ_START)) {
            geoCallback.invoke(geoOrigin, hasLocation(), false);
            geoCallback = null;
        }
        if (requestCode == REQ_START && hasLocation()) web.reload();   // GPS darhol ishlashi uchun
    }

    // ------------------------------------------------------------------ server manzili
    private String serverUrl() {
        String u = getSharedPreferences(PREFS, MODE_PRIVATE).getString(KEY_URL, null);
        return (u == null || u.isEmpty()) ? null : u;
    }

    private boolean isOwnServer(Uri u) {
        if (u != null && DEMO_HOST.equalsIgnoreCase(u.getHost())) return true;
        String base = serverUrl();
        if (base == null || u == null) return false;
        Uri b = Uri.parse(base);
        return u.getHost() != null && u.getHost().equalsIgnoreCase(b.getHost()) && u.getPort() == b.getPort();
    }

    static String normalize(String s) {
        s = s == null ? "" : s.trim();
        if (s.isEmpty()) return null;
        if (!s.toLowerCase().startsWith("http://") && !s.toLowerCase().startsWith("https://")) {
            String host = s.split("[/:]")[0];
            boolean local = host.matches("[0-9.]+") || host.equalsIgnoreCase("localhost") || s.contains(":");
            s = (local ? "http://" : "https://") + s;
        }
        while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        Uri u = Uri.parse(s);
        if (u.getHost() == null || u.getHost().isEmpty() || s.contains(" ")) return null;
        return s;
    }

    private void askServer(final boolean first) {
        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("https://domeningiz.uz");
        input.setSingleLine(true);
        String cur = serverUrl();
        if (cur != null) input.setText(cur);
        LinearLayout box = new LinearLayout(this);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        box.addView(input, new LinearLayout.LayoutParams(MATCH, WRAP));

        final AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("Server manzili")
                .setMessage("Xomashyo tizimi ishlayotgan server manzilini kiriting.\n\nMasalan:\nhttps://domeningiz.uz\nhttp://192.168.1.10:8000")
                .setView(box)
                .setCancelable(!first)
                .setPositiveButton("Saqlash", null)
                .setNegativeButton(first ? "Chiqish" : "Bekor", (d, w) -> { if (first) finish(); })
                .create();
        dialog.setOnShowListener(d -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String u = normalize(input.getText().toString());
            if (u == null) {
                input.setError("Manzil noto'g'ri");
                return;
            }
            getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_URL, u).apply();
            dialog.dismiss();
            setDemo(false);
        }));
        dialog.show();
    }

    // ------------------------------------------------------------------ xato sahifasi
    private void showError(String why) {
        String safe = why == null ? "" : why.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
        String server = serverUrl() == null ? "" : serverUrl().replace("<", "&lt;");
        String html = "<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{font-family:sans-serif;background:#0f172a;color:#f8fafc;padding:24px;text-align:center}"
                + "button{display:block;width:100%;margin-top:12px;padding:14px;border:0;border-radius:10px;font-size:16px;font-weight:700;color:#fff;background:#16a34a}"
                + "button.s{background:#334155}small{color:#94a3b8}</style></head><body>"
                + "<h2>Serverga ulanib bo'lmadi</h2><p>Internetni va server ishlayotganini tekshiring.</p>"
                + "<small>" + server + "<br>" + safe + "</small>"
                + "<button onclick='XomashyoApp.retry()'>Qayta urinish</button>"
                + "<button class='s' onclick='XomashyoApp.changeServer()'>Server manzilini o'zgartirish</button>"
                + "</body></html>";
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    private class Bridge {
        @JavascriptInterface
        public void retry() {
            runOnUiThread(() -> web.loadUrl(startUrl()));
        }

        @JavascriptInterface
        public void changeServer() {
            runOnUiThread(() -> askServer(false));
        }
    }

    // ------------------------------------------------------------------ boshqalar
    private void openExternal(Uri u) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (Exception ignored) { }
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) {
            web.goBack();
            return;
        }
        final boolean demo = isDemo();
        String[] items = demo
                ? new String[]{"Ilovadan chiqish", "Sinov ma'lumotlarini tozalash", "Haqiqiy serverga ulanish"}
                : new String[]{"Ilovadan chiqish", "Server manzilini o'zgartirish", "Sinov rejimiga o'tish (serversiz)"};
        new AlertDialog.Builder(this)
                .setTitle(demo ? "Xomashyo — sinov rejimi" : "Xomashyo")
                .setItems(items, (d, which) -> {
                    if (which == 0) finish();
                    else if (which == 1 && demo) {
                        web.evaluateJavascript("window.XOM_DEMO && XOM_DEMO.reset()", v -> web.loadUrl(DEMO_URL));
                    } else if (which == 1) askServer(false);
                    else if (demo) askServer(false);
                    else setDemo(true);
                })
                .setNegativeButton("Bekor", null)
                .show();
    }

    @Override
    protected void onPause() {
        super.onPause();
        web.onPause();
        CookieManager.getInstance().flush();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onDestroy() {
        if (web != null) web.destroy();
        super.onDestroy();
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
