import { createPlayer } from "./terminal-player.js";

const COPIED_MS = 2000;

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.className = "offscreen";
  document.body.append(area);
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  if (!copied) throw new Error("copy command failed");
}

function setUpCopyButtons() {
  const status = document.querySelector("#copy-status");
  for (const button of document.querySelectorAll("button[data-copy]")) {
    const source = document.getElementById(button.dataset.copy);
    let timer = 0;
    button.hidden = false;
    button.addEventListener("click", async () => {
      let message = "Copied";
      try {
        await copyText(source.textContent);
      } catch {
        message = "Press Ctrl+C";
        window.getSelection().selectAllChildren(source);
      }
      button.textContent = message;
      status.textContent = message === "Copied" ? "Copied to the clipboard" : "Text selected, press Ctrl+C";
      clearTimeout(timer);
      timer = setTimeout(() => {
        button.textContent = "Copy";
        status.textContent = "";
      }, COPIED_MS);
    });
  }
}

async function setUpTerminal() {
  const container = document.querySelector("#terminal");
  try {
    const response = await fetch("demo-data.json");
    if (!response.ok) throw new Error(`demo-data.json: HTTP ${response.status}`);
    createPlayer(container, { data: await response.json(), autoplay: true });
  } catch (error) {
    console.error(error);
    container.textContent = "The terminal replay could not be loaded. The video above shows the same session.";
  }
}

setUpCopyButtons();
setUpTerminal();
