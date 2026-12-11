import {e, icon} from './ui.js';

const amounts = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
const percentages = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 1, style: 'percent'});
const price = amount => Number.isFinite(amount) ? `¥${amounts.format(amount)}` : '待确认';

function expense(label, glyph, amount, description) {
  return `<div class="budget-expense">
    <dt><span class="budget-expense-icon">${icon(glyph)}</span><span>${label}<small>${description}</small></span></dt>
    <dd>${price(amount)}</dd>
  </div>`;
}

export function budgetMarkup(request, route) {
  const budget = request.budget;
  if (!route) {
    return `<div class="trip-budget">
      <section class="budget-summary" aria-labelledby="budget-summary-title">
        <h2 id="budget-summary-title">${icon('wallet')} 计划总预算</h2>
        <p class="budget-total">${price(budget)}</p>
      </section>
      <section class="budget-empty" aria-labelledby="budget-empty-title">
        <h2 id="budget-empty-title">费用明细</h2>
        <p>生成推荐路线后，即可查看项目费用和市内交通估算。</p>
        <a class="quiet" href="#route">前往行程 ${icon('arrow')}</a>
      </section>
    </div>`;
  }

  const total = route.total;
  const comparable = Number.isFinite(total) && Number.isFinite(budget);
  const ratio = comparable && budget > 0 ? total / budget : null;
  const difference = comparable ? Math.round((budget - total) * 100) / 100 : null;
  const overBudget = difference < 0;
  const unknown = Number.isInteger(route.unknown_costs) && route.unknown_costs > 0;
  return `<div class="trip-budget">
    <section class="budget-summary" aria-labelledby="budget-summary-title">
      <div class="budget-summary-head">
        <h2 id="budget-summary-title">${icon('wallet')} 预算概览</h2>
        ${ratio !== null ? `<span class="budget-ratio${overBudget ? ' budget-over' : ''}">已计入 ${percentages.format(ratio)}</span>` : ''}
      </div>
      <dl class="budget-metrics">
        <div><dt>已知费用合计</dt><dd class="budget-total">${price(total)}</dd></div>
        <div><dt>计划总预算</dt><dd>${price(budget)}</dd></div>
      </dl>
      ${ratio !== null ? `<div class="budget-meter" aria-hidden="true"><span class="${overBudget ? 'budget-over' : ''}" style="--budget-fill:${Math.min(1, Math.max(0, ratio)) * 100}%"></span></div>` : ''}
      ${difference !== null ? `<p class="budget-difference${overBudget ? ' budget-over' : ''}"><span>${overBudget ? '已知费用超出预算' : '预算与已知费用差额'}</span><strong>${price(Math.abs(difference))}</strong></p>` : ''}
    </section>
    <section class="budget-costs" aria-labelledby="budget-costs-title">
      <h2 id="budget-costs-title">费用明细</h2>
      <dl>
        ${expense('项目费用', 'pin', route.item_cost, '路线中已有金额的项目')}
        ${expense('市内交通', 'route', route.transport_cost, '路线交通估算')}
      </dl>
    </section>
    ${unknown ? `<aside class="budget-pending" aria-label="待确认费用">
      <strong>${e(route.unknown_costs)} 项费用待确认</strong><p>这些项目暂未计入费用合计。</p>
    </aside>` : ''}
    <p class="budget-footnote">金额来自最近一次生成的路线。手动调整后可重新生成路线，住宿和城际交通费用另计。</p>
  </div>`;
}
