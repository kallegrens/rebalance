(function () {
  var themeBtn = document.getElementById("theme-btn");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var current = document.documentElement.dataset.theme || "dark";
      var next = current === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("rebalance-theme", next);
    });
  }

  var refreshBtn = document.getElementById("refresh-btn");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", function () {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "Refreshing…";
      fetch("/api/refresh", { method: "POST" })
        .then(function (response) {
          if (!response.ok) throw new Error("Refresh failed");
          return response.json();
        })
        .then(function () {
          window.location.reload();
        })
        .catch(function (error) {
          console.error(error);
          refreshBtn.disabled = false;
          refreshBtn.textContent = "Refresh";
          alert("Refresh failed. Check logs.");
        });
    });
  }

  var updatedAt = document.getElementById("updated-at");
  if (updatedAt) {
    fetch("/api/snapshot")
      .then(function (response) { return response.ok ? response.json() : null; })
      .then(function (snapshot) {
        if (!snapshot || !snapshot.generated_at) return;
        var date = new Date(snapshot.generated_at);
        updatedAt.textContent = "Updated " + date.toLocaleString();
      })
      .catch(function () {});
  }
})();
