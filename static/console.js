(() => {
  'use strict';
  const one = selector => document.querySelector(selector);
  const all = selector => document.querySelectorAll(selector);
  const listen = (selector, action, fn) => one(selector)?.addEventListener(action, fn);
  const phone = matchMedia('(max-width:950px)');
  const updateRail = () => {
    if (!one('#rail')) return;
    const open = document.body.classList.contains('nav-changed') === phone.matches;
    one('#rail').inert = !open;
    one('#rail-toggle').setAttribute('aria-expanded', String(open));
    one('.global-search input').placeholder = phone.matches ? 'Search…' : 'Search across ManageBills';
  };
  const toggle = () => {
    document.body.classList.toggle('nav-changed');
    updateRail();
    if (phone.matches && !one('#rail').inert) one('.wordmark').focus();
  };
  updateRail();
  phone.addEventListener('change', () => {
    document.body.classList.remove('nav-changed');
    updateRail();
  });
  listen('#rail-toggle', 'click', toggle);
  listen('.backdrop', 'click', toggle);
  document.addEventListener('click', e => {
    if (!e.target.closest('.account')) one('.account')?.removeAttribute('open');
  });
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && one('.global-search')) {
      e.preventDefault();
      one('.global-search input').focus();
    }
    if (e.key === 'Escape') {
      one('.account')?.removeAttribute('open');
      if (phone.matches && document.body.classList.contains('nav-changed')) toggle();
    }
  });
  listen('.period','submit',e=>{
    const {period,start,end}=e.target.elements;
    if (period.value !== 'custom') return;
    const days = (end.valueAsNumber-start.valueAsNumber)/86400000;
    if (!Number.isFinite(days) || days < 0 || days > 365) {
      e.preventDefault();
      end.setCustomValidity('Select an end date on or after the start, up to 366 days in total.');
      end.reportValidity();
      end.setCustomValidity('');
    }
  });
  all('[data-apply]').forEach(input => input.addEventListener('change', () => {
    if (input.name === 'period' && input.value === 'custom') {
      const dates = one('.dates');
      dates.hidden = false;
      dates.querySelector('input').focus();
    } else input.form.requestSubmit();
  }));
  all('[data-open]').forEach(btn => btn.addEventListener('click', () => document.getElementById(btn.dataset.open).showModal()));
  all('[data-cancel]').forEach(btn => btn.addEventListener('click', () => btn.closest('dialog').close()));
  all('.decision').forEach(form => form.addEventListener('submit', () => {
    const confirm = form.querySelector('button:last-child');
    confirm.disabled = true;
    confirm.textContent = 'Submitting…';
  }));
  listen('#print','click', () => window.print());
  if (one('#searchbar')) one('#searchbar').placeholder = 'Search records';
  all('[data-jump]').forEach(select => select.addEventListener('change', () => {
    if (select.value.startsWith('?')) location.search = select.value;
  }));
  const icons = {add:'plus', change:'pencil', delete:'trash-2', view:'eye'};
  all('.related-widget-wrapper-link img').forEach(img => {
    const link=img.parentElement;
    const icon=document.createElement('i');
    icon.dataset.lucide = icons[link.id.split('_')[0]] || 'square-arrow-out-up-right';
    link.setAttribute('aria-label',link.title || img.alt);
    img.replaceWith(icon);
  });
  window.lucide?.createIcons({attrs:{'stroke-width':1.8,'aria-hidden':true}});
  if (!window.Chart) return;
  const data = id => JSON.parse(document.getElementById(id).textContent);
  Chart.defaults.font.family = 'Inter, sans-serif';
  Chart.defaults.color = '#768196';
  Chart.defaults.font.size = 11;
  Chart.defaults.animation = false;
  const tooltip = {backgroundColor:'#20263b',padding:12,cornerRadius:8,boxPadding:5,usePointStyle:true};
  if (one('#trend')) {
    const trend = data('trend-data');
    const ctx = one('#trend').getContext('2d');
    const fill = ctx.createLinearGradient(0,0,0,235);
    fill.addColorStop(0,'rgba(91,75,230,.28)');
    fill.addColorStop(1,'rgba(91,75,230,.015)');
    const format = new Intl.NumberFormat('en-IN',{style:'currency',currency:trend.currency,maximumFractionDigits:2});
    const line = (label,values,color,backgroundColor) => ({
      label, data:values.map(n=>n/100),borderColor:color,backgroundColor,fill:!!backgroundColor,
      tension:.3,cubicInterpolationMode:'monotone',borderWidth:2.5,pointBackgroundColor:color,pointBorderColor:'#fff',
      pointBorderWidth:2,pointRadius:values.map(n=>n || values.length === 1 ? 4:0),pointHoverRadius:5
    });
    new Chart(ctx, {
      type:'line',
      data:{labels:trend.labels,datasets:[
        line('Captured',trend.gross,'#5b50df',fill),
        line('Refunded',trend.refunds,'#12ac99','transparent')
      ]},
      options:{maintainAspectRatio:false,interaction:{mode:'index',intersect:false},
        scales:{
          x:{grid:{display:false},border:{display:false},ticks:{maxRotation:0,maxTicksLimit:7,padding:9}},
          y:{beginAtZero:true,grace:'8%',grid:{color:'#eef0f6'},border:{display:false},ticks:{maxTicksLimit:6,padding:8,callback:n=>format.format(n).replace(/\.00$/,'')}}
        },
        plugins:{legend:{display:false},tooltip:{...tooltip,callbacks:{label:c=>c.dataset.label+' '+format.format(c.parsed.y)}}}
      }
    });
  }
  if (one('#mix')) {
    const mix=data('mix-data');
    new Chart(one('#mix'),{type:'doughnut',data:{
      labels:mix.map(r=>r.label),
      datasets:[{data:mix.length?mix.map(r=>r.value):[1],backgroundColor:mix.length?['#5b50df','#17b59c','#f5ac53','#77a4fd']:['#eef0fa'],borderRadius:4,borderWidth:2,hoverOffset:3}]
    },options:{cutout:'78%',maintainAspectRatio:false,plugins:{legend:{display:false},tooltip:{...tooltip,enabled:!!mix.length}}}});
  }
})();
