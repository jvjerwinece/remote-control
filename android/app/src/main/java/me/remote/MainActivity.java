package me.remote;
import android.app.*; import android.content.*; import android.net.Uri; import android.os.*; import android.provider.MediaStore;
import android.util.Base64; import android.view.*; import android.webkit.*; import android.widget.*; import java.io.OutputStream;

public class MainActivity extends Activity {
  WebView web; ValueCallback<Uri[]> picker; boolean unlocked, asking, picking;
  protected void onCreate(Bundle b) {
    super.onCreate(b);
    getWindow().setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE);
  }
  protected void onStart() {
    super.onStart();
    if (unlocked || asking) return;
    Intent i = getSystemService(KeyguardManager.class).createConfirmDeviceCredentialIntent("My Remote", "Unlock to continue");
    if (i == null) { Toast.makeText(this, "Set a screen lock on this phone first", 1).show(); finish(); return; }
    asking = true; startActivityForResult(i, 1);
  }
  protected void onStop() {
    super.onStop();
    if (!picking && !asking) { unlocked = false; if (web != null) { web.destroy(); web = null; } setContentView(new View(this)); }
  }
  protected void onActivityResult(int code, int result, Intent data) {
    if (code == 1) {
      asking = false;
      if (result != RESULT_OK) { finish(); return; }
      unlocked = true; if (web == null) open();
    } else if (picker != null) {
      picking = false; picker.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data)); picker = null;
    }
  }
  void open() {
    SharedPreferences p = getPreferences(0); String url = p.getString("url", null);
    if (url == null) { ask(p); return; }
    String host = Uri.parse(url).getHost();
    web = new WebView(this); setContentView(web);
    web.getSettings().setJavaScriptEnabled(true); web.getSettings().setAllowFileAccess(false);
    web.addJavascriptInterface(this, "Phone");
    web.setWebViewClient(new WebViewClient() {
      public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
        return !("https".equals(r.getUrl().getScheme()) && host.equals(r.getUrl().getHost()));
      }
    });
    web.setWebChromeClient(new WebChromeClient() {
      public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams f) {
        picker = cb; picking = true; startActivityForResult(f.createIntent(), 2); return true;
      }
    });
    web.loadUrl(url);
  }
  void ask(SharedPreferences p) {
    EditText e = new EditText(this); e.setHint("https://laptop.your-tailnet.ts.net");
    new AlertDialog.Builder(this).setTitle("Laptop address").setView(e).setCancelable(false).setPositiveButton("Save", (d, w) -> {
      String u = e.getText().toString().trim(); Uri x = Uri.parse(u);
      if ("https".equals(x.getScheme()) && x.getHost() != null && x.getHost().endsWith(".ts.net")) p.edit().putString("url", u).apply();
      open();
    }).show();
  }
  @JavascriptInterface public void save(String name, String data) throws Exception {
    ContentValues v = new ContentValues(); v.put(MediaStore.Downloads.DISPLAY_NAME, name);
    Uri u = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
    try (OutputStream o = getContentResolver().openOutputStream(u)) { o.write(Base64.decode(data, 0)); }
  }
}
