(() => {
  'use strict';

  const main = document.querySelector('body > main');
  const upload = document.getElementById('uploadView');
  const library = document.getElementById('librarySelect');
  const rolePanel = document.getElementById('rolePanel');
  const t = window.uiLocale.text;

  const stack = library.parentElement;
  const label = document.createElement('label');
  label.htmlFor = library.id;
  label.textContent = t('知识库');
  stack.querySelector(':scope > b').replaceWith(label);

  const newLibrary = stack.querySelector('button[onclick="createLibrary()"]');
  const tools = document.createElement('details');
  tools.className = 'library-tools';
  const toolsSummary = document.createElement('summary');
  toolsSummary.textContent = t('整理知识库');
  const actions = document.createElement('div');
  actions.className = 'library-tools-actions';
  for (const button of stack.querySelectorAll(':scope > button')) {
    if (button !== newLibrary) actions.append(button);
  }
  if (newLibrary) stack.append(newLibrary);
  tools.append(toolsSummary, actions);
  stack.append(tools);

  const progress = document.createElement('details');
  progress.className = 'workspace-progress';
  const progressSummary = document.createElement('summary');
  progressSummary.textContent = t('处理进度与索引');
  progress.append(progressSummary);
  const stats = document.querySelector('.stats');
  if (stats) progress.append(stats);
  // When the first API response creates the progress overview, it inserts it next to libraryHint.
  for (const id of ['libraryHint', 'libraryProgressOverview', 'libraryKnowledgePanel', 'knowledgePipeline']) {
    const section = document.getElementById(id);
    if (section) progress.append(section);
  }
  const sidebar = document.getElementById('xz-sidebar');
  const navs = [...sidebar.querySelectorAll('.nav')];
  const steps = document.querySelector('button[data-step="upload"]')?.parentElement;
  if (steps && steps.querySelectorAll(':scope > button[data-step]').length === navs.length) steps.hidden = true;

  upload.after(rolePanel, progress);
  const heading = document.querySelector('.heading h1');
  heading.tabIndex = -1;
  const subtitle = document.querySelector('.heading .subtitle');
  const breadcrumb = main.querySelector(':scope > header > span b');
  const link = document.getElementById('jumpToUpload');
  const views = [
    ['upload', '文档', '处理资料，查看结果，再根据原文提问。'],
    ['results', '知识库与文档', '查看解析内容、图谱与向量索引。'],
    ['qa', '知识问答', '标题和答案保留原文。'],
    ['history', '历史记录', '查看上传任务和先前的问答。'],
  ];

  function renderHeading() {
    const [view, title, description] = views.find(([name]) => !document.getElementById(`${name}View`).hidden) ?? views[0];
    if (main.dataset.view === view) return;
    main.dataset.view = view;
    heading.textContent = t(title);
    subtitle.textContent = t(description);
    breadcrumb.textContent = t(title);
    document.title = `${t(title)} | ${t('序知')}`;
    link.hidden = view !== 'upload';
    rolePanel.hidden = view !== 'upload';
    progress.hidden = view !== 'upload';
    stack.hidden = view === 'history';
    tools.open = false;
  }

  const observer = new MutationObserver(renderHeading);
  for (const [view] of views) observer.observe(document.getElementById(`${view}View`), { attributes: true, attributeFilter: ['hidden'] });
  renderHeading();

  link.addEventListener('click', event => {
    event.preventDefault();
    document.getElementById('addMaterials').focus();
  });
  document.addEventListener('pointerdown', event => {
    if (tools.open && !tools.contains(event.target)) tools.open = false;
  });
  tools.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !tools.open) return;
    tools.open = false;
    toolsSummary.focus();
    event.stopPropagation();
  });
})();
