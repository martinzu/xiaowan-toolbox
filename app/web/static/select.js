// 保留原生 select 的值、选项和 change 事件，用同主题的按钮和列表呈现。
import { esc } from "./api.js";

let seq = 0;
let openInstance = null;

function optionLabel(option) {
  return option?.label.trim() ?? "";
}

function enhanceOne(select) {
  const id = `ui-select-${++seq}`;
  const wrap = document.createElement("div");
  wrap.className = "ui-select";
  wrap.style.width = select.style.width;

  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.id = `${id}-trigger`;
  trigger.className = "ui-select-trigger";
  trigger.setAttribute("aria-haspopup", "listbox");
  trigger.setAttribute("aria-expanded", "false");
  trigger.setAttribute("aria-controls", id);
  trigger.innerHTML = `<span class="ui-select-value"></span><span class="ui-select-caret" aria-hidden="true"></span>`;
  const value = trigger.firstElementChild;
  value.id = `${id}-value`;

  const menu = document.createElement("div");
  menu.className = "ui-select-menu";
  menu.id = id;
  menu.setAttribute("role", "listbox");
  menu.tabIndex = -1;

  const label = select.labels[0];
  const caption = label?.querySelector(":scope > span");
  const accessibleName = select.getAttribute("aria-label");
  if (caption) {
    caption.id ||= `${id}-label`;
    trigger.setAttribute("aria-labelledby", `${caption.id} ${value.id}`);
    menu.setAttribute("aria-labelledby", caption.id);
  } else if (accessibleName) {
    menu.setAttribute("aria-label", accessibleName);
  }

  select.before(wrap);
  wrap.append(select, trigger, menu);
  if (label) label.htmlFor = trigger.id;
  select.classList.add("ui-select-native");

  function sync() {
    const text = optionLabel(select.options[select.selectedIndex]);
    value.textContent = text;
    trigger.title = text;
    trigger.disabled = select.matches(":disabled");
    if (accessibleName) trigger.setAttribute("aria-label", `${accessibleName}：${text}`);
  }

  let activeRow = null;
  function highlight(row) {
    activeRow?.classList.remove("highlighted");
    activeRow = row ?? null;
    if (!activeRow) {
      menu.removeAttribute("aria-activedescendant");
      return;
    }
    activeRow.classList.add("highlighted");
    menu.setAttribute("aria-activedescendant", activeRow.id);
    const top = activeRow.offsetTop;
    const bottom = top + activeRow.offsetHeight;
    if (top < menu.scrollTop) menu.scrollTop = top;
    if (bottom > menu.scrollTop + menu.clientHeight) menu.scrollTop = bottom - menu.clientHeight;
  }

  function renderMenu() {
    menu.innerHTML = Array.from(select.options, (opt, index) => {
      const active = index === select.selectedIndex;
      const disabled = opt.matches(":disabled");
      return `
        <div id="${id}-option-${index}"
             class="ui-select-option ${active ? "active" : ""} ${disabled ? "disabled" : ""}"
             role="option" data-index="${index}" aria-selected="${active}"
             ${disabled ? 'aria-disabled="true"' : ""}>
          <span class="ui-select-option-text">${esc(optionLabel(opt))}</span>
          <span class="ui-select-check" aria-hidden="true">✓</span>
        </div>
      `;
    }).join("");
    highlight(menu.querySelector(".active:not(.disabled)") ?? menu.querySelector(".ui-select-option:not(.disabled)"));
  }

  function close() {
    wrap.classList.remove("open");
    trigger.setAttribute("aria-expanded", "false");
    highlight(null);
    openInstance = null;
  }

  function open() {
    if (select.matches(":disabled")) return;
    openInstance?.close();
    openInstance = { wrap, close };
    wrap.classList.add("open");
    trigger.setAttribute("aria-expanded", "true");
    renderMenu();
    menu.focus({ preventScroll: true });
  }

  function choose(row) {
    const index = Number(row?.dataset.index);
    const option = select.options[index];
    if (!option || option.matches(":disabled")) return;
    const changed = select.selectedIndex !== index;
    select.selectedIndex = index;
    sync();
    close();
    trigger.focus({ preventScroll: true });
    if (!changed) return;

    const page = wrap.closest("#page-root");
    select.dispatchEvent(new Event("change", { bubbles: true }));
    // 部分选项会同步重绘表单，将焦点交还给替换后的控件。
    const replacement = select.id && document.getElementById(select.id);
    if (!wrap.isConnected && replacement instanceof HTMLSelectElement && page?.contains(replacement)) {
      enhanceSelects(page);
      replacement.nextElementSibling.focus({ preventScroll: true });
    }
  }

  trigger.addEventListener("click", (event) => {
    event.stopPropagation();
    if (wrap.classList.contains("open")) close();
    else open();
  });

  trigger.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      open();
    }
  });

  menu.addEventListener("click", (event) => {
    // 阻止外层 label 对选项点击再次执行关联控件的激活行为。
    event.preventDefault();
    event.stopPropagation();
    choose(event.target.closest(".ui-select-option"));
  });

  menu.addEventListener("keydown", (event) => {
    const rows = Array.from(menu.querySelectorAll(".ui-select-option:not(.disabled)"));
    const current = rows.indexOf(activeRow);
    switch (event.key) {
      case "Escape":
        close();
        trigger.focus({ preventScroll: true });
        break;
      case "ArrowDown":
        highlight(rows[Math.min(rows.length - 1, current + 1)]);
        break;
      case "ArrowUp":
        highlight(rows[Math.max(0, current - 1)]);
        break;
      case "Home":
        highlight(rows[0]);
        break;
      case "End":
        highlight(rows.at(-1));
        break;
      case "Enter":
      case " ":
        choose(activeRow);
        break;
      default:
        return;
    }
    event.preventDefault();
  });

  const observer = new MutationObserver(() => {
    sync();
    if (wrap.classList.contains("open")) {
      if (trigger.disabled) close();
      else renderMenu();
    }
  });
  observer.observe(select, { childList: true, subtree: true, attributes: true, characterData: true });
  select.addEventListener("change", sync);
  sync();
}

export function enhanceSelects(root = document) {
  root.querySelectorAll("select:not(.ui-select-native)").forEach(enhanceOne);
}

document.addEventListener("click", (event) => {
  if (!openInstance?.wrap.contains(event.target)) openInstance?.close();
});
document.addEventListener("focusin", (event) => {
  if (!openInstance?.wrap.contains(event.target)) openInstance?.close();
});
