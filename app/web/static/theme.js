// 在样式加载前初始化配色，避免首页先显示另一种主题。
(() => {
  const key = "xiaowan.theme";
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let preference = "system";

  try {
    const saved = window.localStorage.getItem(key);
    if (saved === "light" || saved === "dark") preference = saved;
  } catch {
    // 浏览器禁用站点存储时，本页仍可切换主题。
  }

  function apply() {
    document.documentElement.dataset.theme =
      preference === "system" ? (system.matches ? "dark" : "light") : preference;
  }

  window.xiaowanTheme = {
    get preference() {
      return preference;
    },
    setPreference(value) {
      preference = value;
      apply();
      try {
        if (value === "system") window.localStorage.removeItem(key);
        else window.localStorage.setItem(key, value);
      } catch {
        // 保留本页已经生效的配色。
      }
    },
  };

  apply();
  system.addEventListener("change", apply);
})();
