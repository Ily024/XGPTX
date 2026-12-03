package com.xgpt.os;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.util.Log;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * XGPT standalone capsule: a minimal, security-bound WebView that renders the
 * canonical dashboard served by the local XGPT runtime at 127.0.0.1:41813.
 *
 * Boundaries enforced here:
 *  - only the loopback runtime origin is loaded inside the WebView;
 *  - any other origin is handed to the system browser (never rendered here);
 *  - file/content/universal access from the WebView stays disabled;
 *  - cleartext is permitted only to 127.0.0.1 / localhost (network config);
 *  - a Persian offline card is shown when the runtime is not listening.
 */
public class MainActivity extends Activity {

    private static final String RUNTIME_HOST = "127.0.0.1";
    private static final String RUNTIME_HOST_ALT = "localhost";
    private static final int RUNTIME_PORT = 41813;
    private static final String RUNTIME_HOME = "http://127.0.0.1:" + RUNTIME_PORT;
    private static final String TAG = "XGPT";

    private WebView web;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        web = new WebView(this);
        setContentView(web);

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);          // the React dashboard needs it
        settings.setDomStorageEnabled(true);          // session/tab state lives here
        settings.setAllowFileAccess(false);           // no local FS from the page
        settings.setAllowContentAccess(false);        // no content:// provider access
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (request == null || request.getUrl() == null) {
                    return false;
                }
                Uri uri = request.getUrl();
                if (isRuntimeOrigin(uri)) {
                    return false; // render the canonical runtime in-app
                }
                // Never render a foreign origin inside the capsule: hand it to
                // the system browser so an external link cannot act as XGPT.
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (android.content.ActivityNotFoundException ignored) {
                    // no browser installed: stay where we are
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request,
                                        WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    int code = error != null ? error.getErrorCode() : 0;
                    String description = error != null
                            ? String.valueOf(error.getDescription()) : "";
                    // Diagnostics stay on-device: the exact WebView error is
                    // what distinguishes a stopped runtime from blocked
                    // cleartext, a proxy or a missing permission.
                    Log.e(TAG, "main frame failed code=" + code
                            + " desc=" + description
                            + " url=" + (request.getUrl() != null ? request.getUrl() : "?"));
                    view.loadUrl("file:///android_asset/offline.html?code=" + code
                            + "&desc=" + Uri.encode(description));
                }
            }
        });

        if (savedInstanceState != null) {
            web.restoreState(savedInstanceState);
        } else {
            web.loadUrl(RUNTIME_HOME);
        }
    }

    private static boolean isRuntimeOrigin(Uri uri) {
        if (uri == null || !"http".equals(uri.getScheme())) {
            return false;
        }
        String host = uri.getHost();
        return (RUNTIME_HOST.equals(host) || RUNTIME_HOST_ALT.equals(host))
                && uri.getPort() == RUNTIME_PORT;
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        if (web != null) {
            web.saveState(outState);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
            // Coming back from the offline card (or from an external browser
            // link) must retry the canonical runtime instead of staying on a
            // stale error page.
            String current = web.getUrl();
            if (current == null || !current.startsWith(RUNTIME_HOME)) {
                web.loadUrl(RUNTIME_HOME);
            }
        }
    }

    @Override
    protected void onPause() {
        if (web != null) {
            web.onPause();
        }
        super.onPause();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
