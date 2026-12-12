const themeButton = document.querySelector("#theme");
const root = document.documentElement;

function applyTheme(theme) {
  root.dataset.theme = theme;
  const next = theme === "dark" ? "light" : "dark";
  themeButton.title = `Switch to ${next} mode`;
  themeButton.setAttribute("aria-label", themeButton.title);
  document.querySelector('meta[name="theme-color"]').content =
    getComputedStyle(root).getPropertyValue("--background").trim();
}

applyTheme(root.dataset.theme);
themeButton.hidden = false;
systemDark.addEventListener("change", () => {
  if (!preference) applyTheme(systemDark.matches ? "dark" : "light");
});
themeButton.addEventListener("click", () => {
  preference = root.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(preference);
  try {
    localStorage.setItem("ghstreak.theme", preference);
  } catch {
    // Keep the selection for this page when storage is blocked.
  }
});

const install = document.querySelector("#install");
const command = install.querySelector("code");
const feedback = document.querySelector("#feedback");
let resetFeedback;

install.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(command.textContent);
    feedback.textContent = "Copied!";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(command);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    feedback.textContent = "Command selected. Copy it to your clipboard.";
  }
  clearTimeout(resetFeedback);
  resetFeedback = setTimeout(() => { feedback.textContent = ""; }, 3000);
});

const tabs = document.querySelector(".tabs");
const buttons = tabs.querySelectorAll("button");
const viewer = document.querySelector("dialog");

function selectView(selected) {
  for (const button of buttons) {
    button.setAttribute("aria-pressed", button === selected);
    document.getElementById(button.getAttribute("aria-controls")).hidden = button !== selected;
  }
}

for (const button of buttons) {
  button.addEventListener("click", () => selectView(button));
}
selectView(buttons[0]);
tabs.hidden = false;

for (const link of document.querySelectorAll(".shot")) {
  link.addEventListener("click", (event) => {
    if (!viewer.showModal || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    const image = viewer.querySelector("img");
    image.src = link.href;
    image.alt = link.querySelector("img").alt;
    viewer.showModal();
    viewer.scrollTo(0, 0);
  });
}
viewer.addEventListener("click", () => viewer.close());
