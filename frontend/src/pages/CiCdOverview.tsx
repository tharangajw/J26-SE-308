import React, { useState, useEffect, useMemo } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  GitMerge,
  ShieldCheck,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Network,
  Activity,
  RefreshCw,
  GitPullRequest,
  ChevronLeft,
  ChevronRight,
  Search,
  TrendingUp,
  GitBranch,
  ServerOff,
  Calculator
} from 'lucide-react';
import {
  ResponsiveContainer,
  ComposedChart,
  Line,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  Legend,
  ReferenceLine
} from 'recharts';
import { Card, CardContent } from '../components/ui/Card';
import { Badge } from '../components/ui/Badge';
import {
  PrDetailPanel,
  normalizeDecision,
  getPlainReasonAndAction,
  type CicdRunRecord
} from '../components/cicd/PrDetailPanel';
import { Phase1Dashboard } from './Phase1Dashboard';
import { Phase2Dashboard } from './Phase2Dashboard';
import { Phase3Dashboard } from './Phase3Dashboard';

type OverviewTab = 'overview' | 'phase1' | 'phase2' | 'phase3';

interface TimelinePoint {
  name: string;
  cscore: number;
  coupling: number;
  blast: number;
  restarts: number;
}

interface OverviewSummary {
  totalEvaluations: number;
  passRate: number;
  avgCouplingIndex: number;
  avgBlastRadius: number;
  runtimeRestarts: number;
  runtimeCpu: number;
  runtimeStatus: string;
}

export const CiCdOverview: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const rawTab = searchParams.get('tab');
  const activeTab: OverviewTab =
    rawTab === 'phase1' || rawTab === 'phase2' || rawTab === 'phase3' ? rawTab : 'overview';

  const setActiveTab = (tab: OverviewTab) => {
    if (tab === 'overview') {
      setSearchParams({});
    } else {
      setSearchParams({ tab });
    }
  };

  const [loading, setLoading] = useState(true);
  const [backendConnected, setBackendConnected] = useState<boolean | null>(null);
  const [lastRefreshed, setLastRefreshed] = useState<string>('');
  const [backendThreshold, setBackendThreshold] = useState<number | null>(null);
  const [assessmentRunning, setAssessmentRunning] = useState<boolean>(false);

  const [summary, setSummary] = useState<OverviewSummary>({
    totalEvaluations: 0,
    passRate: 0,
    avgCouplingIndex: 0,
    avgBlastRadius: 0,
    runtimeRestarts: 0,
    runtimeCpu: 0,
    runtimeStatus: 'NOMINAL',
  });

  const [runs, setRuns] = useState<CicdRunRecord[]>([]);
  const [timeline, setTimeline] = useState<TimelinePoint[]>([]);
  const [activeRepos, setActiveRepos] = useState<string[]>([]);
  const [selectedRun, setSelectedRun] = useState<CicdRunRecord | null>(null);

  const [decisionFilter, setDecisionFilter] = useState<'all' | 'LOW_RISK' | 'HIGH_RISK' | 'INCOMPLETE'>('all');
  const [searchTerm, setSearchTerm] = useState('');
  const [currentPage, setCurrentPage] = useState(1);
  const itemsPerPage = 5;

  const fetchOverviewData = async () => {
    try {
      const [ovRes, p3Res, p1Res] = await Promise.all([
        fetch('http://127.0.0.1:8000/api/cicd/overview').catch(() => null),
        fetch('http://127.0.0.1:8000/api/phase3/dashboard').catch(() => null),
        fetch('http://127.0.0.1:8000/api/phase1/dashboard').catch(() => null),
      ]);

      if (ovRes && ovRes.ok) {
        const data = await ovRes.json();
        setBackendConnected(true);
        setActiveRepos(data.activeRepos || []);
        const mappedRuns: CicdRunRecord[] = (data.runs || []).map((r: any) => {
          const dec = normalizeDecision(r);
          return {
            ...r,
            cscore: r.cscore ?? null,
            decision: dec,
            status: dec === 'LOW_RISK' ? 'Passed' : dec === 'INCOMPLETE' ? 'Incomplete' : 'Blocked',
          };
        });
        setRuns(mappedRuns);
        if (data.summary) setSummary(data.summary);
        setTimeline(data.timeline || []);
      } else {
        setBackendConnected(false);
        setRuns([]);
        setTimeline([]);
      }

      if (p3Res && p3Res.ok) {
        const p3Data = await p3Res.json();
        if (typeof p3Data?.latest?.threshold === 'number') {
          setBackendThreshold(p3Data.latest.threshold);
        }
        const p3Status = p3Data?.liveLogs?.status;
        if (p3Status === 'running') {
          setAssessmentRunning(true);
        } else if (p1Res && p1Res.ok) {
          const p1Data = await p1Res.json();
          setAssessmentRunning(p1Data?.liveLogs?.status === 'running');
        } else {
          setAssessmentRunning(false);
        }
      } else if (p1Res && p1Res.ok) {
        const p1Data = await p1Res.json();
        setAssessmentRunning(p1Data?.liveLogs?.status === 'running');
      }

      setLastRefreshed(new Date().toLocaleTimeString());
    } catch {
      setBackendConnected(false);
      setRuns([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchOverviewData();
    const interval = setInterval(fetchOverviewData, 5000);
    return () => clearInterval(interval);
  }, []);

  const filteredRuns = useMemo(() => {
    return runs.filter((r) => {
      const dec = normalizeDecision(r);
      const matchesFilter = decisionFilter === 'all' || dec === decisionFilter;
      const q = searchTerm.toLowerCase();
      const matchesSearch =
        r.id.toLowerCase().includes(q) ||
        r.service.toLowerCase().includes(q) ||
        r.title.toLowerCase().includes(q);
      return matchesFilter && matchesSearch;
    });
  }, [runs, decisionFilter, searchTerm]);

  const totalPages = Math.max(1, Math.ceil(filteredRuns.length / itemsPerPage));
  const paginatedRuns = filteredRuns.slice((currentPage - 1) * itemsPerPage, currentPage * itemsPerPage);

  useEffect(() => {
    setCurrentPage(1);
  }, [decisionFilter, searchTerm]);

  const latestRun = runs[0] || null;
  const latestDecision = latestRun ? normalizeDecision(latestRun) : null;
  const latestPlain = latestRun ? getPlainReasonAndAction(latestRun, backendThreshold) : null;

  return (
    <div className="h-full bg-background text-text-primary p-4 lg:p-6 overflow-y-auto space-y-6">
      {/* ── Top Header ── */}
      <div className="flex flex-wrap lg:flex-nowrap justify-between items-center bg-surface border border-border rounded-xl p-4 shadow-sm gap-4">
        <div className="flex items-center gap-4">
          <div className="w-12 h-12 bg-brand-cicd/10 border border-brand-cicd/20 rounded-xl flex items-center justify-center">
            <ShieldCheck className="text-brand-cicd w-6 h-6" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-bold text-lg text-text-primary tracking-wide">
                CI/CD Pull Request Risk Gate
              </h1>
              <Badge variant={backendConnected ? 'success' : 'destructive'}>
                {backendConnected ? 'Engine Connected' : 'Engine Disconnected'}
              </Badge>
              {assessmentRunning && <Badge variant="warning">Assessment Running</Badge>}
            </div>
            <p className="text-xs text-text-secondary mt-1">
              Checks code history, API dependencies, and live test health before a Pull Request is merged.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            onClick={() => window.open('https://github.com/apps/cscore-engine/installations/new', '_blank', 'noopener,noreferrer')}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-brand-cicd/40 bg-brand-cicd/10 hover:bg-brand-cicd/20 text-xs font-semibold text-brand-cicd transition-colors"
            title="Connect a GitHub repository via C-Score GitHub App"
          >
            <GitBranch className="w-3.5 h-3.5" />
            Connect Repo
          </button>
          <button
            onClick={() => navigate('/dimensions/cicd/calculation')}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border bg-surface-secondary hover:bg-surface text-xs font-semibold text-text-primary transition-colors"
          >
            <Calculator className="w-3.5 h-3.5 text-brand-cicd" />
            Calculation Logic &amp; Simulator
          </button>
          <button
            onClick={fetchOverviewData}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border bg-surface-secondary hover:bg-surface text-xs text-text-secondary hover:text-text-primary transition-colors"
            title="Refresh data"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>{lastRefreshed || 'Sync'}</span>
          </button>
        </div>
      </div>

      {/* ── Backend Disconnected Banner ── */}
      {backendConnected === false && (
        <div className="bg-rose-500/5 border border-rose-500/30 rounded-xl p-5 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <ServerOff className="w-5 h-5 text-rose-400 shrink-0" />
            <div>
              <div className="text-sm font-bold text-text-primary">Backend Engine Not Connected</div>
              <p className="text-xs text-text-secondary">
                Start the C-Score FastAPI server (<code className="font-mono text-rose-400">uvicorn app.main:app --reload</code>) to view live PR evaluations.
              </p>
            </div>
          </div>
          <button
            onClick={fetchOverviewData}
            className="px-3 py-1.5 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 border border-rose-500/40 text-rose-300 text-xs font-semibold"
          >
            Retry Connection
          </button>
        </div>
      )}

      {/* ── Integrated Navigation Tabs ── */}
      <div className="flex flex-wrap gap-2 bg-surface border border-border rounded-xl p-1.5">
        {[
          { id: 'overview' as const, label: 'Overview', icon: ShieldCheck },
          { id: 'phase1' as const, label: '1. Code History (Phase 1)', icon: GitMerge },
          { id: 'phase2' as const, label: '2. API & Dependencies (Phase 2)', icon: Network },
          { id: 'phase3' as const, label: '3. Runtime Health (Phase 3)', icon: Activity },
        ].map((tab) => {
          const Icon = tab.icon;
          const isActive = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={`flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-semibold transition-colors ${
                isActive
                  ? 'bg-brand-cicd/15 text-text-primary border border-brand-cicd/40'
                  : 'text-text-secondary hover:text-text-primary hover:bg-surface-secondary/60'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* ── TAB CONTENT ── */}
      {activeTab === 'phase1' && <Phase1Dashboard embedded />}
      {activeTab === 'phase2' && <Phase2Dashboard embedded />}
      {activeTab === 'phase3' && <Phase3Dashboard embedded />}

      {activeTab === 'overview' && (
        <div className="space-y-6">
          {/* ── Plain-Language Status Summary Cards ── */}
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
            <Card>
              <CardContent className="p-4 space-y-2">
                <div className="text-xs text-text-secondary">Connected Project</div>
                <div className="text-sm font-bold font-mono text-text-primary truncate flex items-center gap-1.5">
                  <GitBranch className="w-4 h-4 text-brand-cicd shrink-0" />
                  {activeRepos.length > 0 ? activeRepos.join(', ') : 'No repository connected'}
                </div>
                <div className="text-[11px] text-text-muted">
                  {activeRepos.length > 0 ? `${activeRepos.length} active repository` : 'Install the GitHub App to begin'}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-4 space-y-2">
                <div className="text-xs text-text-secondary">Assessment Status</div>
                <div className="text-sm font-bold text-text-primary">
                  {assessmentRunning ? 'Running PR Checks...' : 'Idle — Listening for PRs'}
                </div>
                <div className="text-[11px] text-text-muted">
                  {summary.totalEvaluations} PR check(s) recorded • {summary.passRate}% pass rate
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-4 space-y-2">
                <div className="text-xs text-text-secondary">Latest PR Verdict</div>
                {latestRun && latestDecision ? (
                  <>
                    <div className="flex items-center gap-2">
                      <Badge
                        variant={
                          latestDecision === 'LOW_RISK'
                            ? 'success'
                            : latestDecision === 'INCOMPLETE'
                            ? 'warning'
                            : 'destructive'
                        }
                      >
                        {latestDecision === 'LOW_RISK'
                          ? 'Low Risk — Safe'
                          : latestDecision === 'INCOMPLETE'
                          ? 'Incomplete'
                          : 'High Risk — Blocked'}
                      </Badge>
                      <span className="font-mono text-sm font-bold text-text-primary">
                        {latestRun.cscore !== null ? `${latestRun.cscore.toFixed(1)}%` : 'N/A'}
                      </span>
                    </div>
                    <div className="text-[11px] text-text-muted truncate">
                      {latestRun.id} ({latestRun.service})
                    </div>
                  </>
                ) : (
                  <>
                    <div className="text-sm font-semibold text-text-muted">No PR evaluated yet</div>
                    <div className="text-[11px] text-text-muted">Open a Pull Request to run checks</div>
                  </>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-4 space-y-2">
                <div className="text-xs text-text-secondary">Pipeline Action</div>
                <div className="text-xs text-text-primary leading-relaxed">
                  {latestPlain ? latestPlain.nextAction : 'No action required.'}
                </div>
                {backendThreshold !== null && (
                  <div className="text-[11px] font-mono text-text-muted">
                    Backend Gate: &le; {backendThreshold}%
                  </div>
                )}
              </CardContent>
            </Card>
          </div>

          {/* ── 3 Assessment Phases (Plain-Language Summary) ── */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <button
              type="button"
              onClick={() => setActiveTab('phase1')}
              className="text-left p-4 rounded-xl bg-surface border border-border hover:border-blue-500/40 transition-colors space-y-1"
            >
              <div className="text-xs font-semibold text-blue-400">Phase 1 — Code History</div>
              <div className="text-xs text-text-secondary">
                Checks how often services change together over the last 30 days.
              </div>
              <div className="text-[11px] font-mono text-text-muted pt-1">
                Avg Coupling: {summary.avgCouplingIndex}
              </div>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('phase2')}
              className="text-left p-4 rounded-xl bg-surface border border-border hover:border-purple-500/40 transition-colors space-y-1"
            >
              <div className="text-xs font-semibold text-purple-400">Phase 2 — API &amp; Dependencies</div>
              <div className="text-xs text-text-secondary">
                Checks for breaking API changes and how many services depend on them.
              </div>
              <div className="text-[11px] font-mono text-text-muted pt-1">
                Avg Blast Radius: {summary.avgBlastRadius}
              </div>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('phase3')}
              className="text-left p-4 rounded-xl bg-surface border border-border hover:border-amber-500/40 transition-colors space-y-1"
            >
              <div className="text-xs font-semibold text-amber-400">Phase 3 — Runtime Health</div>
              <div className="text-xs text-text-secondary">
                Runs the service in an isolated test environment to check crashes &amp; errors.
              </div>
              <div className="text-[11px] font-mono text-text-muted pt-1">
                Restarts: {summary.runtimeRestarts} • Status: {summary.runtimeStatus}
              </div>
            </button>
          </div>

          {/* ── Selected PR Detail Panel ── */}
          {selectedRun && (
            <PrDetailPanel
              run={selectedRun}
              threshold={backendThreshold}
              onClose={() => setSelectedRun(null)}
              onOpenPhaseTab={(tab) => setActiveTab(tab)}
            />
          )}

          {/* ── Recent Pull Requests Table ── */}
          <Card>
            <CardContent className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="font-semibold text-sm text-text-primary flex items-center gap-2">
                    <GitPullRequest className="w-4 h-4 text-brand-cicd" />
                    Recent Pull Request Decisions
                  </h2>
                  <p className="text-xs text-text-secondary mt-0.5">
                    Click any row to see why it passed, was blocked, or needs more evidence.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-text-muted absolute left-2.5 top-2" />
                    <input
                      type="text"
                      value={searchTerm}
                      onChange={(e) => setSearchTerm(e.target.value)}
                      placeholder="Search PR or service..."
                      className="pl-8 pr-3 py-1.5 rounded-lg bg-surface-secondary border border-border text-xs text-text-primary placeholder:text-text-muted focus:outline-none focus:border-brand-cicd"
                    />
                  </div>
                  <select
                    value={decisionFilter}
                    onChange={(e) => setDecisionFilter(e.target.value as any)}
                    className="px-2.5 py-1.5 rounded-lg bg-surface-secondary border border-border text-xs text-text-primary focus:outline-none"
                  >
                    <option value="all">All Decisions</option>
                    <option value="LOW_RISK">Low Risk (Safe)</option>
                    <option value="HIGH_RISK">High Risk (Blocked)</option>
                    <option value="INCOMPLETE">Incomplete</option>
                  </select>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-border/60 text-[11px] uppercase tracking-wider text-text-muted">
                      <th className="py-2.5 px-3">Pull Request</th>
                      <th className="py-2.5 px-3">Service</th>
                      <th className="py-2.5 px-3">Plain-Language Summary</th>
                      <th className="py-2.5 px-3">C-Score</th>
                      <th className="py-2.5 px-3">Decision</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40 text-xs">
                    {paginatedRuns.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-8 text-center text-text-muted">
                          No matching Pull Request evaluations found.
                        </td>
                      </tr>
                    ) : (
                      paginatedRuns.map((run) => {
                        const dec = normalizeDecision(run);
                        const { reason } = getPlainReasonAndAction(run, backendThreshold);
                        const isSelected = selectedRun?.id === run.id && selectedRun?.service === run.service;
                        return (
                          <tr
                            key={`${run.id}-${run.service}-${run.time}`}
                            onClick={() => setSelectedRun(run)}
                            className={`cursor-pointer transition-colors ${
                              isSelected ? 'bg-brand-cicd/10' : 'hover:bg-surface-secondary/50'
                            }`}
                          >
                            <td className="py-3 px-3 font-mono font-semibold text-text-primary whitespace-nowrap">
                              {run.id}
                              <div className="text-[10px] font-sans font-normal text-text-muted">{run.time}</div>
                            </td>
                            <td className="py-3 px-3 font-mono text-brand-cicd whitespace-nowrap">{run.service}</td>
                            <td className="py-3 px-3 text-text-secondary max-w-md">{reason}</td>
                            <td className="py-3 px-3 font-mono font-bold text-text-primary whitespace-nowrap">
                              {run.cscore !== null ? `${run.cscore.toFixed(1)}%` : 'N/A'}
                            </td>
                            <td className="py-3 px-3 whitespace-nowrap">
                              {dec === 'LOW_RISK' ? (
                                <Badge variant="success" className="gap-1">
                                  <CheckCircle2 className="w-3 h-3" /> Low Risk
                                </Badge>
                              ) : dec === 'INCOMPLETE' ? (
                                <Badge variant="warning" className="gap-1">
                                  <AlertTriangle className="w-3 h-3" /> Incomplete
                                </Badge>
                              ) : (
                                <Badge variant="destructive" className="gap-1">
                                  <XCircle className="w-3 h-3" /> Blocked
                                </Badge>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>

              {totalPages > 1 && (
                <div className="flex items-center justify-between pt-2 border-t border-border/50 text-xs text-text-muted">
                  <span>
                    Page {currentPage} of {totalPages}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                      disabled={currentPage === 1}
                      className="p-1.5 rounded bg-surface-secondary border border-border disabled:opacity-40"
                    >
                      <ChevronLeft className="w-3.5 h-3.5" />
                    </button>
                    <button
                      onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                      disabled={currentPage === totalPages}
                      className="p-1.5 rounded bg-surface-secondary border border-border disabled:opacity-40"
                    >
                      <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {/* ── Optional Technical Trend Chart ── */}
          {timeline.length > 0 && (
            <details className="rounded-xl border border-border bg-surface p-4">
              <summary className="cursor-pointer font-semibold text-xs text-text-secondary hover:text-text-primary flex items-center gap-2 select-none">
                <TrendingUp className="w-4 h-4 text-brand-cicd" />
                Technical Trend Chart (Recent Pull Requests)
              </summary>
              <div className="h-56 w-full mt-4">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={timeline} margin={{ top: 10, right: 20, left: -10, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#252C35" vertical={false} />
                    <XAxis dataKey="name" stroke="#8B95A3" fontSize={11} tickLine={false} />
                    <YAxis stroke="#8B95A3" fontSize={11} domain={[0, 100]} tickLine={false} />
                    <RechartsTooltip
                      contentStyle={{
                        backgroundColor: '#10141A',
                        borderColor: '#252C35',
                        borderRadius: '8px',
                        fontSize: '12px',
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: '11px' }} />
                    {backendThreshold !== null && (
                      <ReferenceLine
                        y={backendThreshold}
                        stroke="#EF4444"
                        strokeDasharray="4 4"
                        label={{ value: `Gate (${backendThreshold}%)`, fill: '#EF4444', fontSize: 10, position: 'right' }}
                      />
                    )}
                    <Area type="monotone" dataKey="cscore" name="C-Score (%)" stroke="#3B82F6" fill="#3B82F6" fillOpacity={0.15} />
                    <Line type="monotone" dataKey="restarts" name="Pod Restarts" stroke="#EF4444" strokeWidth={2} dot={{ r: 3 }} />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  );
};
