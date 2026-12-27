<%@ page contentType="text/html;charset=UTF-8" pageEncoding="UTF-8" session="false" %>
<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light">
<title>日终对账 · 证券运营中心</title>
<link rel="icon" href="assets/logo.svg">
<link rel="stylesheet" href="assets/portal.css">
<script type="module" src="assets/portal.js"></script>
</head>
<body>
<noscript>请启用 JavaScript 后刷新。本系统的脚本均在本机提供。</noscript>
<main id="access" class="entry">
  <div class="signin">
    <div class="brand"><img width="42" height="42" src="assets/logo.svg" alt="">证券运营中心</div>
    <h1>登录日终对账平台</h1>
    <p class="muted">使用本机管理员分配的账号访问授权范围。</p>
    <form id="login" method="post" action="gateway/sessions">
      <label>账号<input name="username" required maxlength="128" autocomplete="username"></label>
      <label>密码<input name="password" required type="password" maxlength="512" autocomplete="current-password"></label>
      <div id="login-error" role="alert"></div>
      <button class="primary" disabled>登录</button>
    </form>
    <p class="muted caption">请勿在共享终端保存密码。离开时请退出登录。</p>
  </div>
</main>
<div id="workspace" hidden>
  <aside>
    <div class="brand"><img width="36" height="36" src="assets/logo.svg" alt="">日终对账</div>
    <nav aria-label="业务导航">
      <% String[][] pages = {{"home","值班首页"},{"files","文件中心"},{"batches","批次中心"},
               {"cases","差异工作台"},{"reports","报告与签收"},{"admin","配置与审计"}};
         for (String[] tab : pages) { %>
      <a href="#<%= tab[0] %>" data-tab="<%= tab[0] %>"><svg aria-hidden="true" viewBox="0 0 24 24">
        <use href="assets/icons.svg#<%= tab[0] %>"></use></svg><%= tab[1] %></a>
      <% } %>
    </nav>
    <div class="account">
      <strong id="name"></strong>
      <span id="roles"></span>
      <button type="button" id="logout">退出登录</button>
    </div>
  </aside>
  <main>
    <header>
      <h1 id="title"></h1>
      <div class="controls">
        <label>核对范围<select id="scope"></select></label>
        <button type="button" id="refresh">刷新</button>
      </div>
    </header>
    <div id="notice" role="status" aria-live="polite"></div>
    <div id="body"></div>
  </main>
</div>
<dialog id="modal" aria-labelledby="modal-title">
  <div class="line"><h2 id="modal-title"></h2><button type="button" id="dismiss" aria-label="关闭窗口">关闭</button></div>
  <div id="modal-body"></div>
  <div id="modal-error" role="alert"></div>
</dialog>
</body>
</html>
