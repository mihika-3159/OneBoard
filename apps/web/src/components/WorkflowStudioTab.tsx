import {LoadState,ListPager,AlertDialog} from './ScreenSupport';
import React, { useState, useEffect, useCallback } from 'react';
import {
  ReactFlow,
  Controls,
  Background,
  applyNodeChanges,
  applyEdgeChanges,
  Node,
  Edge,
  NodeChange,
  EdgeChange,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  Play,
  Sparkles,
  CheckCircle2,
  AlertTriangle,
  Plus,
  BookOpen,
  ArrowRight,
  ShieldCheck,
  RotateCcw,
} from 'lucide-react';
import { api } from '../services/api';
import { useInferenceOperation } from './useInferenceOperation';
import { WorkflowDef } from '../types';
import { WorkflowOperationsPanel } from './WorkflowOperationsPanel';

export const WorkflowStudioTab: React.FC = () => {
  const inference = useInferenceOperation();
  const [screenLoading,setScreenLoading]=useState(true),[screenError,setScreenError]=useState('');
  const [workflowPage,setWorkflowPage]=useState(0);
  const [workflows, setWorkflows] = useState<WorkflowDef[]>([]);
  const [selectedWorkflow, setSelectedWorkflow] = useState<WorkflowDef | null>(null);
  const [nodes, setNodes] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [schedule, setSchedule] = useState<any>(null);
  const [scheduleTime, setScheduleTime] = useState('09:00');
  const [scheduleDay, setScheduleDay] = useState('*');
  const [advancedCron,setAdvancedCron]=useState('');
  const [missedPolicy,setMissedPolicy]=useState('coalesce');
  const [scheduleZone, setScheduleZone] = useState('UTC');
  const [scheduleEnabled, setScheduleEnabled] = useState(false);
  const [scheduleBusy,setScheduleBusy] = useState(false);
  const [scheduleLoaded,setScheduleLoaded] = useState(false);
  const [scheduleError,setScheduleError] = useState<string|null>(null);

  useEffect(()=>{
    const id=selectedWorkflow?.id;
    let cancelled=false;
    setScheduleLoaded(false);
    setSchedule(null);
    setScheduleError(null);
    if (!id) return;
    api.getSchedules().then(rows=>{
      if(cancelled)return;
      const row=rows.find(x=>x.workflow_id===id);
      setSchedule(row||null);
      const [minute,hour,,,day]=(row?.cron||'0 9 * * *').split(' ');
      const simple=/^\d{1,2} \d{1,2} \* \* (\*|mon|tue|wed|thu|fri|sat|sun)$/.test(row?.cron||'0 9 * * *');
      setAdvancedCron(simple?'':row.cron);
      setMissedPolicy(row?.missed_policy||'coalesce');
      setScheduleTime(simple?hour.padStart(2,'0')+':'+minute.padStart(2,'0'):'09:00');
      setScheduleDay(day);
      setScheduleZone(row?.timezone||'UTC');
      setScheduleEnabled(Boolean(row?.enabled));
      setScheduleLoaded(true);
    }).catch(e=>{if(!cancelled)setScheduleError(e instanceof Error?e.message:'Schedule lookup failed');});
    return ()=>{cancelled=true};
  },[selectedWorkflow?.id,selectedWorkflow?.version]);

  const saveSchedule=async()=>{
    if(!selectedWorkflow||!scheduleLoaded||!scheduleTime||!scheduleZone.trim())return;
    setScheduleBusy(true);
    setScheduleError(null);
    try {
      const [hour,minute]=scheduleTime.split(':').map(Number);
      const row=await api.saveSchedule(selectedWorkflow.id,advancedCron.trim()||`${minute} ${hour} * * ${scheduleDay}`,scheduleZone.trim(),scheduleEnabled,missedPolicy);
      setSchedule(row);
    } catch(e) {setScheduleError(e instanceof Error?e.message:'Schedule update failed');}
    finally {setScheduleBusy(false);}
  };

  // Natural Language Prompt Generator & Teach a Process
  const [promptText, setPromptText] = useState(
    'Every Friday, review overdue invoices, calculate total outstanding balance, require founder approval, and send reminder emails.'
  );
  const [isGenerating, setIsGenerating] = useState(false);
  const [isRunning, setIsRunning] = useState(false);
  const [runError,setRunError]=useState<string|null>(null);
  const [executionOutput, setExecutionOutput] = useState<any | null>(null);
  const [pendingApprovals, setPendingApprovals] = useState<any[]>([]);

  // Teach a Process mode
  const [isTeachModal, setIsTeachModal] = useState(false);
  const [teachDesc, setTeachDesc] = useState('');

  useEffect(() => {
    loadWorkflows();
    loadApprovals();
  }, []);

  const loadWorkflows = async () => {
    setScreenLoading(true);setScreenError('');
    try {
      const data = await api.getWorkflows();
      setWorkflows(data);setWorkflowPage(p=>Math.min(p,Math.max(0,Math.ceil(data.length/25)-1)));
      if (data.length > 0 && !selectedWorkflow) {
        selectWorkflow(data[0]);
      }
    } catch (e) {
      setScreenError(e instanceof Error?e.message:'Error loading workflows');
    } finally {setScreenLoading(false)}
  };

  const loadApprovals = async () => {
    try {
      const apps = await api.getPendingApprovals();
      setPendingApprovals(apps);
    } catch (e) {
      console.error('Error loading approvals', e);
    }
  };

  const selectWorkflow = (wf: WorkflowDef) => {
    setSelectedWorkflow(wf);
    const flowNodes = (wf.nodes || []).map((n) => ({
      id: n.id,
      position: n.position || { x: 100, y: 100 },
      data: { label: n.data?.label || n.id },
      style: {
        background: n.type === 'approval' ? '#7f1d1d' : n.type === 'trigger' ? '#312e81' : '#0f172a',
        color: '#f8fafc',
        border: '1px solid #334155',
        borderRadius: '0.75rem',
        padding: '10px 16px',
        fontSize: '12px',
        fontWeight: '600',
        width: 180,
      },
    }));
    const flowEdges = (wf.edges || []).map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      animated: true,
      style: { stroke: '#6366f1', strokeWidth: 2 },
    }));
    setNodes(flowNodes);
    setEdges(flowEdges);
    setExecutionOutput(null);
  };

  const onNodesChange = useCallback(
    (changes: NodeChange[]) => setNodes((nds) => applyNodeChanges(changes, nds)),
    []
  );
  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) => setEdges((eds) => applyEdgeChanges(changes, eds)),
    []
  );

  const handleGenerateWorkflow = async () => {
    setIsGenerating(true);
    try {
      const generated = await inference.run("/workflows/generate", {prompt: promptText});
      const created = await api.createWorkflow(generated);
      await loadWorkflows();
      selectWorkflow(created);
    } catch (e) {
      console.error('Generation failed', e);
    } finally {
      setIsGenerating(false);
    }
  };

  const handleTeachProcess = async () => {
    setIsGenerating(true);
    try {
      const generated = await inference.run("/workflows/teach-process", {description: teachDesc});
      const created = await api.createWorkflow(generated);
      await loadWorkflows();
      selectWorkflow(created);
      setIsTeachModal(false);
      setTeachDesc('');
    } catch (e) {
      console.error('Teach a Process failed', e);
    } finally {
      setIsGenerating(false);
    }
  };

  const handleRunWorkflow = async (dryRun: boolean = false) => {
    if (!selectedWorkflow) return;
    setIsRunning(true);
    setRunError(null);
    try {
      const res = await api.executeWorkflow(selectedWorkflow.id, dryRun);
      setExecutionOutput(res);
      await loadApprovals();
    } catch (e) {
      setRunError(e instanceof Error?e.message:'Workflow execution response unavailable');
    } finally {
      setIsRunning(false);
    }
  };

  const handleApprovePending = async (requestId: string) => {
    try {
      // The API has ALREADY resumed the existing run during approval.
      // Starting a separate execution here would duplicate actions.
      const resolution = await api.resolveApproval(requestId, 'approve');
      if (resolution.run) setExecutionOutput(resolution.run);
      await loadApprovals();
    } catch (e) {
      console.error('Approval resolution failed', e);
    }
  };

  return (
    <div className="space-y-6">
      <LoadState loading={screenLoading} error={screenError} empty={!workflows.length?'No workflows recorded. Create one to get started.':undefined} retry={()=>void loadWorkflows()}/>
      {inference.indicator}
      <WorkflowOperationsPanel selected={selectedWorkflow} onUpdated={wf=>{setWorkflows(old=>old.map(x=>x.id===wf.id?wf:x));selectWorkflow(wf);}} />
      {/* Header bar */}
      <div className="p-5 rounded-2xl glass-panel flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 mb-1">
            <span className="px-2.5 py-0.5 text-xs font-semibold rounded-full bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
              Visual Automation Builder
            </span>
            <span className="text-xs text-slate-400">React Flow DAG Execution Engine with Human Checkpoints</span>
          </div>
          <h1 className="text-xl font-bold text-white">Visual Workflow Studio & Process Teacher</h1>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => setIsTeachModal(true)}
            className="flex items-center gap-1.5 px-3.5 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold rounded-xl border border-slate-700 transition"
          >
            <BookOpen className="w-3.5 h-3.5 text-indigo-400" />
            Teach OneBoard a Process
          </button>
          <button
            onClick={() => handleRunWorkflow(false)}
            disabled={isRunning || !selectedWorkflow || selectedWorkflow.is_active===false}
            className="flex items-center gap-1.5 px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold rounded-xl transition shadow-lg shadow-indigo-600/20"
          >
            <Play className="w-3.5 h-3.5 fill-white" />
            {isRunning ? 'Executing DAG...' : 'Execute Workflow'}
          </button>
        </div>
      </div>

      {selectedWorkflow && <section aria-label="Workflow schedule" className="p-4 rounded-2xl glass-panel space-y-3 text-xs">
        <h2 className="text-sm font-bold text-white">Scheduled execution</h2>
        <p className="text-slate-400">Opt-in only. Choose coalescing, skipping or bounded catch-up for missed slots. Pending approvals or uncertain runs pause execution. No external delivery.</p>
        {scheduleError && <p role="alert" className="text-rose-300">{scheduleError}</p>}
        <div className="flex flex-wrap gap-3 items-end">
          <label className="space-y-1">Local run time
            <input aria-label="Local run time" className="block bg-slate-900 border rounded p-2 text-white" type="time" value={scheduleTime} onChange={e=>setScheduleTime(e.target.value)} disabled={!scheduleLoaded||scheduleBusy}/>
          </label>
          <label className="space-y-1">Repeat
            <select aria-label="Repeat schedule" className="block bg-slate-900 border rounded p-2 text-white" value={scheduleDay} onChange={e=>setScheduleDay(e.target.value)} disabled={!scheduleLoaded||scheduleBusy}>
              {['*','mon','tue','wed','thu','fri','sat','sun'].map(day=><option key={day} value={day}>{day==='*'?'Every day':day.toUpperCase()}</option>)}
            </select>
          </label>
          <label className="space-y-1">IANA timezone
            <input aria-label="IANA timezone" className="block bg-slate-900 border rounded p-2 text-white" value={scheduleZone} onChange={e=>setScheduleZone(e.target.value)} disabled={!scheduleLoaded||scheduleBusy}/>
          </label>
          <label className="space-y-1">Advanced five-field cron (optional)
            <input aria-label="Advanced cron" className="block bg-slate-900 border rounded p-2" placeholder="0 9 1 * *" value={advancedCron} onChange={e=>setAdvancedCron(e.target.value)} disabled={!scheduleLoaded||scheduleBusy}/>
          </label>
          <label className="space-y-1">Missed slots
            <select aria-label="Missed slot policy" className="block bg-slate-900 border rounded p-2" value={missedPolicy} onChange={e=>setMissedPolicy(e.target.value)} disabled={!scheduleLoaded||scheduleBusy}>
              <option value="coalesce">Coalesce</option><option value="skip">Skip</option><option value="catch_up">Catch up one per pass</option>
            </select>
          </label>
          <label className="flex gap-2 items-center"><input type="checkbox" checked={scheduleEnabled} onChange={e=>setScheduleEnabled(e.target.checked)} disabled={!scheduleLoaded||scheduleBusy}/>Enable automatic execution</label>
          <button className="px-3 py-2 rounded bg-indigo-600 disabled:opacity-50" onClick={saveSchedule} disabled={!scheduleLoaded||scheduleBusy}>Save schedule</button>
        </div>
        {schedule && <p role="status" className="text-slate-300">
          {schedule.enabled?'Schedule enabled':'Schedule paused'}.
          {schedule.enabled&&` Next due (UTC): ${new Date(schedule.next_due_at*1000).toISOString()}.`}
          {schedule.last_status&&` Status: ${schedule.last_status}.`}
        </p>}
      </section>}

      {/* Natural Language Workflow Generator Bar */}
      <div className="p-4 rounded-2xl bg-indigo-950/20 border border-indigo-500/30 flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
        <div className="flex items-center gap-2 text-indigo-400 text-xs font-bold whitespace-nowrap">
          <Sparkles className="w-4 h-4" /> Natural Language Generator:
        </div>
        <input
          type="text"
          aria-label="Describe workflow automation" value={promptText}
          onChange={(e) => setPromptText(e.target.value)}
          placeholder="Describe an automation in plain English..."
          className="flex-1 px-3.5 py-2 bg-slate-900 text-white text-xs rounded-xl border border-slate-800 focus:outline-none focus:border-indigo-500"
        />
        <button
          onClick={handleGenerateWorkflow}
          disabled={isGenerating}
          className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold rounded-xl transition whitespace-nowrap shadow-md shadow-indigo-600/20"
        >
          {isGenerating ? 'Generating DAG...' : 'Generate & Visualize'}
        </button>
      </div>

      {/* Pending Approval Gates (Human-in-the-loop) */}
      {pendingApprovals.length > 0 && (
        <div className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/30 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-amber-300 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-400" />
              Human Approval Gate Pending ({pendingApprovals.length} action)
            </span>
            <span className="text-[10px] text-amber-300/80">Workflow paused at high-risk step</span>
          </div>
          {pendingApprovals.map((app) => (
            <div key={app.id} className="p-3 rounded-lg bg-slate-900 border border-slate-800 flex items-center justify-between text-xs">
              <div>
                <div className="font-semibold text-white">{app.title}</div>
                <div className="text-[11px] text-slate-400">{app.description}</div>
                <details><summary>Review immutable approval payload</summary><pre className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(app.payload,null,2)}</pre></details>
              </div>
              <button
                disabled={!app.payload?.payload_digest}
                onClick={() => handleApprovePending(app.id)}
                className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold rounded-lg transition flex items-center gap-1"
              >
                <CheckCircle2 className="w-3.5 h-3.5" /> Approve & Resume
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Main Studio View: Workflows List + Canvas */}
      <div className="grid grid-cols-1 lg:grid-cols-4 gap-6">
        {/* Workflows List */}
        <div className="space-y-3">
          <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">Saved Workflows</h2>
          <div className="space-y-2">
            <ListPager page={workflowPage} total={workflows.length} size={25} onChange={setWorkflowPage}/>
            {workflows.slice(workflowPage*25,(workflowPage+1)*25).map((w) => (
              <button type="button" aria-pressed={selectedWorkflow?.id===w.id}
                key={w.id}
                onClick={() => selectWorkflow(w)}
                className={`w-full text-left p-3.5 rounded-xl border cursor-pointer transition ${
                  selectedWorkflow?.id === w.id
                    ? 'bg-indigo-600/10 border-indigo-500/50 text-white'
                    : 'bg-slate-900/60 border-slate-800 text-slate-300 hover:border-slate-700'
                }`}
              >
                <div className="font-semibold text-xs">{w.name}</div>
                <div className="text-[11px] text-slate-400 line-clamp-1 mt-0.5">{w.description}</div>
                <div className="text-[10px] text-slate-500 mt-2 font-mono flex items-center justify-between">
                  <span>Trigger: {w.trigger_type}</span>
                  <span className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-300">
                    {w.nodes?.length || 0} nodes
                  </span>
                </div>
              </button>
            ))}
          </div>
        </div>

        {/* React Flow Canvas */}
        <div className="lg:col-span-3 space-y-4">
          {selectedWorkflow&&<details className="glass-panel p-3 rounded-xl space-y-2"><summary className="font-semibold">Workflow text alternative</summary><section aria-label="Workflow structure"><h3 className="font-semibold">Steps and dependencies: {selectedWorkflow.name}</h3><p className="text-xs text-slate-300">Steps are listed in stored order; connections describe execution dependencies, not a guaranteed serial order.</p><ol className="list-decimal pl-5 space-y-1">{(selectedWorkflow.nodes||[]).map(n=><li key={n.id}><strong>{n.data?.label||n.id}</strong> ({n.type})</li>)}</ol><h4 className="font-semibold">Connections</h4>{selectedWorkflow.edges?.length?<ul className="list-disc pl-5">{selectedWorkflow.edges.map((edge,i)=><li key={edge.id||i}>{selectedWorkflow.nodes?.find(n=>n.id===edge.source)?.data?.label||edge.source} to {selectedWorkflow.nodes?.find(n=>n.id===edge.target)?.data?.label||edge.target}</li>)}</ul>:<p>No connections recorded.</p>}</section></details>}
          <div className="h-[480px] rounded-2xl border border-slate-800/80 bg-[#090d16] relative overflow-hidden">
            <ReactFlow
              nodes={nodes}
              edges={edges}
              onlyRenderVisibleElements
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              fitView
            >
              <Background color="#1e293b" gap={16} />
              <Controls className="bg-slate-900 border-slate-800 text-white fill-white" />
            </ReactFlow>

            <div className="absolute top-3 left-3 bg-slate-900/80 backdrop-blur px-3 py-1.5 rounded-lg border border-slate-800 text-xs text-slate-300 flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-indigo-400"></span>
              Active Graph: {selectedWorkflow?.name || 'Workflow Canvas'}
            </div>
          </div>

          {runError&&<p role="alert" className="text-sm text-red-300">Execution request failed: {runError}. Retry the same workflow to reconcile the pending request.</p>}
          {/* Execution Output Drawer */}
          {executionOutput && (
            <div className="p-4 rounded-xl bg-slate-900 border border-slate-800 space-y-3">
              <div className="flex items-center justify-between text-xs">
                <span className="font-bold text-white flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  Execution Status: {executionOutput.status}
                </span>
                <span className="font-mono text-slate-400 text-[11px]">
                  Run ID: {executionOutput.id}
                </span>
              </div>

              {executionOutput.verified_success && (
                <div className="p-2.5 rounded-lg bg-emerald-950/20 border border-emerald-500/30 text-emerald-300 text-xs">
                  Outcome Verified: {executionOutput.verification_details?.assertion}
                </div>
              )}

              <div className="space-y-1.5 text-xs">
                <div className="font-semibold text-slate-300">Node Step Results:</div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {Object.entries(executionOutput.step_results || {}).map(([nodeId, res]: [string, any]) => (
                    <div key={nodeId} className="p-2.5 rounded-lg bg-slate-800/60 border border-slate-700/60 text-[11px]">
                      <div className="font-semibold text-indigo-300">{res.label || nodeId}</div>
                      <div className="text-slate-400 mt-0.5">Status: {res.status}</div>
                      {res.result && (
                        <div className="font-mono text-[10px] text-slate-500 mt-1 truncate">
                          {JSON.stringify(res.result)}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Teach a Process Modal */}
      {isTeachModal && (
        <AlertDialog label="Teach OneBoard a Repetitive Process" onClose={()=>{if(!isGenerating)setIsTeachModal(false)}}>
          <div className="p-6 rounded-2xl bg-slate-900 border border-slate-700 max-w-xl w-full space-y-4">
            <h3 className="text-lg font-bold text-white flex items-center gap-2">
              <BookOpen className="w-5 h-5 text-indigo-400" />
              Teach OneBoard a Repetitive Process
            </h3>
            <p className="text-xs text-slate-400 leading-relaxed">
              Describe a multi-step routine you perform manually. OneBoard deconstructs the steps, matches authorized tools, sets up approval gates, and prepares an automated executable workflow.
            </p>
            <textarea
              rows={4}
              aria-label="Describe manual process" value={teachDesc}
              onChange={(e) => setTeachDesc(e.target.value)}
              placeholder="e.g. When a new customer signs up for Enterprise, fetch their company domain, draft a customized welcome message with the API onboarding guide, and request my approval before sending..."
              className="w-full px-3.5 py-2.5 bg-slate-800 text-white text-xs rounded-xl border border-slate-700 focus:outline-none focus:border-indigo-500"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setIsTeachModal(false)}
                className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold rounded-xl"
              >
                Cancel
              </button>
              <button
                onClick={handleTeachProcess}
                disabled={isGenerating || !teachDesc.trim()}
                className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold rounded-xl transition"
              >
                {isGenerating ? 'Synthesizing...' : 'Create & Verify Automation'}
              </button>
            </div>
          </div>
        </AlertDialog>
      )}
    </div>
  );
};
