import React, { useState, useEffect } from 'react';
import { AlertTriangle, ArrowRight } from 'lucide-react';
import { api } from '../services/api';
import { DashboardMetrics, BusinessProfile, ProactiveAlert } from '../types';

interface OverviewTabProps {
  onNavigate: (tab: string) => void;
}

export const OverviewTab: React.FC<OverviewTabProps> = ({ onNavigate }) => {
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [business, setBusiness] = useState<BusinessProfile | null>(null);
  const [alerts, setAlerts] = useState<ProactiveAlert[]>([]);
  const [loadError, setLoadError] = useState(false);

  useEffect(() => {
    loadData();
  }, []);

  const loadData = async () => {
    try {
      const [m, b, a] = await Promise.all([
        api.getMetrics(),
        api.getBusiness(),
        api.getAlerts(),
      ]);
      setMetrics(m);
      setBusiness(b);
      setAlerts(a);
      setLoadError(false);
    } catch (e) {
      setLoadError(true);
      setMetrics(null);
      console.error('Error loading dashboard data', e);
    }
  };

  const currency = business?.currency || 'USD';
  const formatMoney = (amount: number): string => {
    try {
      return new Intl.NumberFormat('en', {
        style: 'currency', currency, maximumFractionDigits: 2,
      }).format(amount);
    } catch {
      return `${amount.toLocaleString()} ${currency}`;
    }
  };
  const figuresAvailable = metrics !== null && metrics.financial_data_status === 'recorded';

  return (
    <div className="oneboard-overview space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4 pb-4 border-b border-slate-700">
        <div>
          <p className="text-slate-400">Workspace overview</p>
          <h1 className="text-white">{business?.name || 'Your workspace'}</h1>
          <p className="text-slate-300 mt-2">Review business records, outstanding commitments and decisions.</p>
        </div>
        <button onClick={() => onNavigate('boardroom')} className="btn-primary px-4 py-2 flex items-center gap-2">
          Convene Council <ArrowRight aria-hidden="true" className="w-4 h-4" />
        </button>
      </header>

      {loadError && (
        <div role="alert" className="text-rose-300 border-b border-slate-700 pb-4">
          Dashboard records could not be loaded. No financial amounts have been inferred.
        </div>
      )}
      {alerts.length > 0 && (
        <section aria-label="Outstanding alerts" className="border-b border-slate-700 pb-4">
          <div className="flex items-start gap-2 text-amber-200">
            <AlertTriangle aria-hidden="true" className="w-5 h-5 shrink-0 mt-1" />
            <div>
              <h2>{alerts[0].title}</h2>
              <p className="text-slate-300">{alerts[0].description}</p>
              <button onClick={() => onNavigate('operations')} className="overview-link mt-2">Review alerts in Operations</button>
            </div>
          </div>
        </section>
      )}

      <section aria-label="Financial records" className="space-y-4">
        <h2 className="text-white">Financial records</h2>
        {metrics && (
          <p className="text-slate-300">
            Financial figures are user-recorded and not independently reconciled.
            {metrics.financial_data_status === 'needs_review'
              ? ' Invalid or ambiguous entries require correction before any runway assessment.'
              : ''}
          </p>
        )}
        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-4 border-y border-slate-700 py-4">
          <div>
            <dt className="text-slate-300">Net cash runway</dt>
            <dd className="overview-value text-white">{figuresAvailable && metrics?.runway_months !== null && metrics?.runway_months !== undefined
              ? `${metrics.runway_months} months` : 'Unavailable'}</dd>
            <dd className="text-slate-400">Cash: {metrics ? formatMoney(metrics.cash_balance) : 'Unavailable'} · Burn: {metrics ? formatMoney(metrics.monthly_burn) : 'Unavailable'}/mo</dd>
          </div>
          <div>
            <dt className="text-slate-300">Overdue receivables</dt>
            <dd className="overview-value text-white">{metrics ? formatMoney(metrics.overdue_receivables_amount) : 'Unavailable'}</dd>
            <dd className="text-slate-400">{metrics ? `${metrics.overdue_invoices_count} overdue invoice records` : 'No source records loaded'}</dd>
            <dd><button onClick={() => onNavigate('workflows')} className="overview-link">Run Recovery</button></dd>
          </div>
          <div>
            <dt className="text-slate-300">Monthly recurring revenue</dt>
            <dd className="overview-value text-white">{metrics ? formatMoney(metrics.mrr) : 'Unavailable'}</dd>
            <dd className="text-slate-400">{metrics ? `${metrics.active_customers_count} active customer records (unverified)` : 'No source records loaded'}</dd>
          </div>
          <div>
            <dt className="text-slate-300">Accountability index</dt>
            <dd className="overview-value text-white">Not assessed</dd>
            <dd className="text-slate-400">No independently verified outcome score yet</dd>
          </div>
        </dl>
        <p className="text-slate-400">Historical financial trajectory is unavailable. This is a current snapshot of recorded data.</p>
        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div><dt className="text-slate-400">Recurring expenses</dt><dd>{metrics ? formatMoney(metrics.monthly_burn) : 'Unavailable'}</dd></div>
          <div><dt className="text-slate-400">Last record update</dt><dd>{metrics?.financial_data_updated_at || 'Not available'}</dd></div>
        </dl>
        <button onClick={() => onNavigate('finance')} className="overview-link">Review finance and ledger</button>
      </section>

      <section aria-label="Executive council" className="border-t border-slate-700 pt-4 space-y-4">
        <h2 className="text-white">Executive council</h2>
        <p className="text-slate-300">Choose an agenda for the advisers. Model availability and outcomes are verified separately.</p>
        <ul className="divide-y divide-slate-700">
          {[
            ['Chief of Staff', 'Executive Office'],
            ['Finance Adviser', 'Finance'],
            ['Marketing Adviser', 'Growth'],
            ['Operations Adviser', 'Operations'],
            ['Technology Adviser', 'Engineering'],
          ].map(([role, department]) => (
            <li key={role} className="flex flex-wrap justify-between gap-2 py-2">
              <span className="font-medium text-slate-100">{role}</span>
              <span className="text-slate-400">{department}</span>
            </li>
          ))}
        </ul>
        <button onClick={() => onNavigate('command')} className="overview-link">Ask Founder Command Center</button>
      </section>
    </div>
  );
};
