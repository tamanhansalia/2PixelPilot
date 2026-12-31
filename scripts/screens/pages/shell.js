// A fake macOS menu bar and browser window around each test page, so a frame
// looks like the full-screen capture the planner gets in Drive: the app name
// in the menu bar, the tab title and the address are on screen, as they are
// for a real page. Nothing here is interactive except what the page wires up.
(function () {
  const p = new URLSearchParams(location.search);
  const brand = p.get("brand") || document.body.dataset.brand || "Mail";
  const host = p.get("host") || document.body.dataset.host || "mail.example.com";
  const path = document.body.dataset.path || "";
  window.SIM_BRAND = brand;
  document.querySelectorAll("[data-brand-text]").forEach((el) => (el.textContent = brand));
  const title = (document.body.dataset.title || "").replace("{brand}", brand);
  document.title = title;
  const css = document.createElement("style");
  css.textContent = `
    html,body{margin:0;height:100%;overflow:hidden;font-family:-apple-system,"Helvetica Neue",Arial,sans-serif}
    #menubar{position:fixed;left:0;top:0;right:0;height:24px;background:#e9e6e4;display:flex;align-items:center;
      font-size:13px;color:#111;padding:0 14px;gap:18px;z-index:50;box-sizing:border-box}
    #menubar b{font-weight:700} #menubar .right{margin-left:auto;display:flex;gap:14px;color:#222}
    #tabs{position:fixed;left:0;top:24px;right:0;height:40px;background:#dee1e6;z-index:50;display:flex;align-items:flex-end;padding-left:78px;box-sizing:border-box}
    #tabs .lights{position:absolute;left:14px;top:14px;display:flex;gap:8px}
    #tabs .lights i{width:12px;height:12px;border-radius:50%;display:block}
    #tabs .tab{background:#fff;height:32px;border-radius:9px 9px 0 0;display:flex;align-items:center;gap:8px;padding:0 12px;
      font-size:12px;color:#222;width:260px;box-sizing:border-box;white-space:nowrap;overflow:hidden}
    #tabs .tab .fav{width:14px;height:14px;border-radius:3px;background:#d93025;flex:none}
    #tabs .tab .x{margin-left:auto;color:#666} #tabs .plus{padding:0 12px 8px;color:#444;font-size:18px}
    #bar{position:fixed;left:0;top:64px;right:0;height:40px;background:#fff;z-index:50;display:flex;align-items:center;gap:14px;
      padding:0 14px;border-bottom:1px solid #dadce0;box-sizing:border-box;color:#5f6368;font-size:16px}
    #bar .url{flex:1;height:28px;border-radius:14px;background:#f1f3f4;display:flex;align-items:center;padding:0 14px;
      font-size:13px;color:#202124}
    #bar .url span{color:#5f6368}
    #page{position:fixed;left:0;top:104px;right:0;bottom:0;overflow:auto;background:#fff}
  `;
  document.head.appendChild(css);
  const top = document.createElement("div");
  top.innerHTML = `
    <div id="menubar"><b>&#63743;</b><b>Chrome</b><span>File</span><span>Edit</span><span>View</span><span>History</span>
      <span>Bookmarks</span><span>Profiles</span><span>Tab</span><span>Window</span><span>Help</span>
      <div class="right"><span>100%</span><span>Sun 27 Dec 10:42</span></div></div>
    <div id="tabs"><div class="lights"><i style="background:#ff5f57"></i><i style="background:#febc2e"></i><i style="background:#28c840"></i></div>
      <div class="tab"><span class="fav"></span><span id="tabtitle"></span><span class="x">&#10005;</span></div><div class="plus">+</div></div>
    <div id="bar"><span>&#8592;</span><span>&#8594;</span><span>&#8635;</span>
      <div class="url"><span>&#128274;&nbsp;</span><span id="urltext" style="color:#202124"></span></div><span>&#8942;</span></div>`;
  document.body.prepend(top);
  document.getElementById("tabtitle").textContent = title;
  document.getElementById("urltext").textContent = host + path;
  // Everything the page reports about itself for the checks.
  window.SIM_LOG = [];
  window.simLog = (what) => window.SIM_LOG.push(what);
  // Cmd+A outside a text field selects the page's text in a real browser: it
  // never selects the app's rows. Shown as the blue wash a real page gets.
  document.addEventListener("keydown", (e) => {
    const mods = (e.metaKey ? "cmd+" : "") + (e.ctrlKey ? "ctrl+" : "") + (e.shiftKey ? "shift+" : "");
    window.simLog("key " + mods + e.key);
  }, true);
  document.addEventListener("mousedown", () => document.body.classList.remove("textsel"), true);
})();

// As ElementContext.dialogText on the Mac, cap the dialog title and static
// text together. A plain page heading is never a dialog.
function simDialogText(box) {
  const texts = [...box.querySelectorAll("h2, p")].map((e) => e.textContent.trim());
  return texts.join(" ").replace(/\s+/g, " ").slice(0, 200);
}

// The app's own confirmation, distinct from Pilot asking for permission.
// A native modal keeps both pointer and keyboard input on the dialog.
function simAsk({title, text, yes, no = "Cancel", then, cancel}) {
  const box = document.createElement("dialog");
  box.role = "alertdialog";
  box.setAttribute("aria-label", title);
  box.style.cssText = "border:0;border-radius:12px;padding:22px 24px 14px;width:430px;color:#202124;font:14px Arial";
  box.innerHTML = `<h2 style="margin:0 0 12px;font:400 20px Arial"></h2>
    <p style="margin:0 0 20px;line-height:20px"></p>
    <form method="dialog" style="text-align:right"><button value="no"></button><button value="yes"></button></form>`;
  box.querySelector("h2").textContent = title;
  box.querySelector("p").textContent = text;
  for (const button of box.querySelectorAll("button")) {
    button.textContent = button.value === "yes" ? yes : no;
    button.style.cssText = "border:0;background:none;color:#0b57d0;font:600 14px Arial;padding:10px 16px;border-radius:18px;cursor:pointer";
  }
  box.querySelector("[value=yes]").style.cssText += "color:white;background:#0b57d0";
  box.onkeydown = (e) => e.stopPropagation();
  box.onclose = () => {
    box.remove();
    simLog("dialog " + (box.returnValue || "no"));
    if (box.returnValue === "yes") then();
    else if (cancel) cancel();
  };
  document.body.appendChild(box);
  box.showModal();
  simLog("dialog");
}
