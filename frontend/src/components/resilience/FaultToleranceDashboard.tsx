import React, { useState, useEffect, useRef } from 'react';
import * as XLSX from 'xlsx';
import { 
  Shield, Zap, Activity, RotateCcw, Server,
  Database, TrendingUp, RefreshCw,
  Sparkles, X, Brain, Trash2, History, Download,
  Radio
} from 'lucide-react';
import {
  mockFaultTypes,
  mockInitialFaultMetrics,
  mockDefaultCardSettings,
  mockInitialActivities,
  generateInitialHistory,
  type Service,
  type FaultMetrics,
  type CardSetting,
  type HistoryPoint,
  type ActiveFault,
  type ActiveChaosEvent,
  type AiRecommendation,
  type RecentActivity,
  type AiFailurePrediction,
  type KubernetesChaosLog,
  type KubernetesValidationSnapshot,
  mockTelemetrySources
} from '../../data/mockData';
import { ChaosEngineeringSuite } from './ChaosEngineeringSuite';
import { TelemetryTrends } from './TelemetryTrends';
import { ResilienceOverview } from './ResilienceOverview';
import './FaultToleranceDashboard.css';

interface FaultToleranceDashboardProps {
  standaloneChaos?: boolean;
}

export const FaultToleranceDashboard: React.FC<FaultToleranceDashboardProps> = ({ standaloneChaos = false }) => {
  const [isSimulation, setIsSimulation] = useState(true);
  const [metrics, setMetrics] = useState<FaultMetrics>(mockInitialFaultMetrics);
  const [history, setHistory] = useState<HistoryPoint[]>(generateInitialHistory());
  const [services, setServices] = useState<Service[]>([]);
  const [mainViewMode, setMainViewMode] = useState<'overview' | 'telemetry' | 'chaos'>(standaloneChaos ? 'chaos' : 'overview');

  useEffect(() => {
    setMainViewMode(standaloneChaos ? 'chaos' : 'overview');
  }, [standaloneChaos]);

  const [cardSettings, setCardSettings] = useState<Record<string, CardSetting>>(mockDefaultCardSettings);

  const [activeFaults, setActiveFaults] = useState<ActiveFault[]>([]);
  const [activeChaosEvent, setActiveChaosEvent] = useState<ActiveChaosEvent | null>(null);

  const [activities, setActivities] = useState<RecentActivity[]>(mockInitialActivities);
  const [activityFilter, setActivityFilter] = useState<'ALL' | 'INJECT' | 'HEAL' | 'ALERT'>('ALL');

  const [aiPrediction, setAiPrediction] = useState<AiFailurePrediction>({
    failureProbability: 12,
    riskLevel: 'LOW',
    predictedFailureTimeSec: 0,
    targetService: 'None (Healthy)',
    confidence: 94.8
  });

  const [deviceHardware, setDeviceHardware] = useState<any>(null);
  const [coreProductConnected, setCoreProductConnected] = useState(false);
  const [kubernetesValidation, setKubernetesValidation] = useState<KubernetesValidationSnapshot | null>(null);
  const [kubernetesConnected, setKubernetesConnected] = useState(false);

  const [autoRefresh, setAutoRefresh] = useState(true);
  const [aiPanelOpen, setAiPanelOpen] = useState(false);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiRecommendations, setAiRecommendations] = useState<AiRecommendation[]>([]);
  const [aiError, setAiError] = useState('');
  const [aiGeneratedAt, setAiGeneratedAt] = useState<string | null>(null);
  const [aiProviderUsed, setAiProviderUsed] = useState('Gemini');
  const [aiFallbackReason, setAiFallbackReason] = useState('');

  const simulationRef = useRef(isSimulation);
  simulationRef.current = isSimulation;

  const servicesRef = useRef(services);
  servicesRef.current = services;

  const activeFaultsRef = useRef(activeFaults);
  activeFaultsRef.current = activeFaults;

  const logActivity = (type: RecentActivity['type'], title: string, description: string, status: RecentActivity['status']) => {
    const newAct: RecentActivity = {
      id: `act-${Date.now()}-${Math.random()}`,
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
      type,
      title,
      description,
      status
    };
    setActivities(prev => [newAct, ...prev.slice(0, 29)]);
  };

  const updateCardSetting = (faultId: string, key: keyof CardSetting, value: string | number) => {
    setCardSettings(prev => ({
      ...prev,
      [faultId]: {
        ...prev[faultId],
        [key]: value
      }
    }));
  };

  // Check backend availability (gracefully falls back to mock live simulation)
  useEffect(() => {
    const checkBackend = async () => {
      try {
        const res = await fetch('http://localhost:3010/api/resilience/score');
        if (res.ok) {
          const data = await res.json();
          setCoreProductConnected(Boolean(data.sources?.coreProductPrometheus));
          setKubernetesConnected(Boolean(data.sources?.kubernetes));
          setKubernetesValidation(data.kubernetesValidation ?? null);
          setMetrics(data.metrics);
          if (data.services && data.services.length > 0) {
            setServices(data.services.map((service: Omit<Service, 'status'> & { status: 'HEALTHY' | 'DEGRADED' | 'OFFLINE' }) => ({
              ...service,
              status: service.status === 'HEALTHY' ? 'ONLINE' : service.status,
              faultType: service.faultType ?? null,
              port: service.port ?? null,
              restarts: service.restarts ?? null
            })));
          } else {
            setServices([]);
          }
          if (data.aiPrediction) {
            setAiPrediction(data.aiPrediction);
          }
          if (data.deviceHardware) {
            setDeviceHardware(data.deviceHardware);
          }
          if (data.activeChaos && !data.activeChaos.status.toLowerCase().includes('healed') && !data.activeChaos.status.toLowerCase().includes('recovered') && !data.activeChaos.status.toLowerCase().includes('completed')) {
            setActiveChaosEvent({
              service: data.activeChaos.serviceName,
              targetId: data.activeChaos.serviceId,
              time: new Date(data.activeChaos.injectedAt).toLocaleTimeString(),
              type: data.activeChaos.faultType,
              status: data.activeChaos.status,
              recoveryTime: data.activeChaos.metricsSnapshot?.mttrObservedSec ? `${data.activeChaos.metricsSnapshot.mttrObservedSec}s` : undefined,
              engine: data.activeChaos.engine,
              experimentName: data.activeChaos.experimentName,
              latencyMs: data.activeChaos.latencyMs,
              errorRatePercent: data.activeChaos.errorRatePercent,
              kubernetesLogs: data.activeChaos.kubernetesLogs,
              metricsSnapshot: data.activeChaos.metricsSnapshot,
              selfHealingValidation: data.activeChaos.selfHealingValidation
            });
          } else {
            setActiveChaosEvent(null);
          }
          // ✅ Append real backend metrics to history every poll cycle so Historical Telemetry Trends stays live
          if (data.metrics) {
            setHistory(prev => {
              const next = [...prev];
              if (next.length >= 5000) next.shift();
              next.push({
                timestamp: new Date().toISOString(),
                cpu: data.metrics.cpu ?? 0,
                memory: data.metrics.memory ?? 0,
                latency: data.metrics.latency ?? 0,
                errorRate: data.metrics.errorRate ?? 0,
                availability: data.metrics.availability ?? 100,
                score: data.metrics.score ?? 0
              });
              return next;
            });
          }
          setIsSimulation(false);
        }
      } catch {
        setIsSimulation(true);
        setCoreProductConnected(false);
        setServices([]);
      }
    };
    checkBackend();
    const interval = setInterval(checkBackend, 5 * 60 * 1000);
    return () => clearInterval(interval);
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetch('http://localhost:3010/api/resilience/history?limit=100000')
      .then(async response => {
        if (!response.ok) throw new Error('Unable to load saved telemetry history.');
        return response.json() as Promise<{ history?: Array<{
          timestamp: string;
          cpu: number;
          memory: number;
          latency: number;
          errorRate: number;
          availability: number;
          score: number;
        }> }>;
      })
      .then(data => {
        if (cancelled || !Array.isArray(data.history)) return;
        setHistory(data.history.map(point => ({
          timestamp: point.timestamp,
          cpu: point.cpu,
          memory: point.memory,
          latency: point.latency,
          errorRate: point.errorRate,
          availability: point.availability,
          score: point.score
        })));
      })
      .catch(error => console.warn('Could not load saved resilience history:', error));
    return () => { cancelled = true; };
  }, []);

  // Main Simulation Loop driven by mock telemetry engine
  useEffect(() => {
    const runSimulationStep = async () => {
      if (!simulationRef.current || !autoRefresh) return;

      const currentServices = servicesRef.current;

      const offlineCount = currentServices.filter(s => s.status === 'OFFLINE').length;
      const degradedCount = currentServices.filter(s => s.status === 'DEGRADED').length;

      let baseCpu = 0;
      let baseMem = 0;
      let baseLatency = 0;
      let baseErrorRate = 0;
      let totalRestarts = 0;

      currentServices.forEach(s => {
        totalRestarts += s.restarts ?? 0;

        if (s.status === 'OFFLINE') {
          baseLatency += 1200;
          baseErrorRate += 22;
          baseCpu += 2;
          baseMem += 5;
        } else if (s.status === 'DEGRADED') {
          const fType = s.faultType;
          if (fType === 'LATENCY') {
            baseLatency += 2500;
            baseCpu += s.cpu + (Math.random() * 8 - 4);
            baseMem += s.memory + (Math.random() * 4 - 2);
            baseErrorRate += Math.random() * 1.2;
          } else if (fType === 'API_ERROR') {
            baseErrorRate += 35;
            baseLatency += s.latency + 150 + Math.random() * 100;
            baseCpu += s.cpu + 10;
            baseMem += s.memory + 5;
          } else if (fType === 'HIGH_CPU') {
            baseCpu += 94 + (Math.random() * 5);
            baseMem += s.memory + 15;
            baseLatency += s.latency + 400;
            baseErrorRate += 2.5;
          } else if (fType === 'HIGH_MEMORY') {
            baseMem += 92 + (Math.random() * 5);
            baseCpu += s.cpu + 15;
            baseLatency += s.latency + 300;
            baseErrorRate += 1.8;
          } else if (fType === 'RATE_LIMIT') {
            baseErrorRate += 15 + Math.random() * 10;
            baseLatency += s.latency + 200;
            baseCpu += s.cpu + 5;
            baseMem += s.memory + 5;
          } else {
            baseLatency += 800;
            baseErrorRate += 15;
            baseCpu += 45;
            baseMem += 55;
          }
        } else {
          const flucCpu = s.cpu + (Math.random() * 6 - 3);
          const flucMem = s.memory + (Math.random() * 4 - 2);
          const flucLat = s.latency + (Math.random() * 10 - 5);
          
          baseCpu += flucCpu;
          baseMem += flucMem;
          baseLatency += flucLat;
          baseErrorRate += Math.random() * 0.3;
        }
      });

      const avgCpu = Math.min(100, Math.max(0, Math.floor(baseCpu / currentServices.length)));
      const avgMem = Math.min(100, Math.max(0, Math.floor(baseMem / currentServices.length)));
      const avgLatency = Math.floor(baseLatency / currentServices.length);
      const avgErrorRate = parseFloat(Math.min(100, Math.max(0, baseErrorRate / currentServices.length)).toFixed(2));
      
      const availability = offlineCount > 0 
        ? parseFloat((99.9 - (offlineCount * 4.5) - (Math.random() * 0.5)).toFixed(2))
        : parseFloat(Math.max(0, 99.9 - (avgErrorRate * 0.2)).toFixed(2));

      const failoverSuccess = (offlineCount > 0 || degradedCount > 0) ? (offlineCount > 1 ? 65 : 80) : 100;
      const simulatedMttr = (offlineCount > 0 || degradedCount > 0) ? 18 : 12;

      let evaluation: { totalScore: number; maturity: FaultMetrics['maturity'] };
      try {
        const response = await fetch('http://localhost:3010/api/resilience/evaluate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            availability,
            cpu: avgCpu,
            memory: avgMem,
            errorRate: avgErrorRate,
            restarts: totalRestarts,
            mttr: simulatedMttr,
            latency: avgLatency,
            failoverSuccess,
          }),
        });
        if (!response.ok) return;
        evaluation = await response.json();
      } catch {
        return;
      }
      const score = evaluation.totalScore;
      const maturity = evaluation.maturity;

      // Dynamic AI Failure Prediction Engine
      const activeFList = activeFaultsRef.current;
      if (activeFList.length > 0) {
        const topFault = activeFList[0];
        const prob = Math.min(98, Math.max(70, Math.floor(68 + activeFList.length * 12)));
        setAiPrediction({
          failureProbability: prob,
          riskLevel: prob > 85 ? 'CRITICAL' : 'HIGH',
          predictedFailureTimeSec: topFault.remainingSec,
          targetService: topFault.targetId,
          confidence: 96.4
        });
      } else {
        const baseProb = Math.min(25, Math.floor(avgCpu * 0.2 + avgErrorRate * 4));
        setAiPrediction({
          failureProbability: baseProb,
          riskLevel: baseProb > 20 ? 'MEDIUM' : 'LOW',
          predictedFailureTimeSec: 0,
          targetService: 'None (System Nominal)',
          confidence: 94.8
        });
      }

      const newMetrics: FaultMetrics = {
        cpu: avgCpu,
        memory: avgMem,
        availability,
        latency: avgLatency,
        errorRate: avgErrorRate,
        restarts: totalRestarts,
        mttr: (offlineCount > 0 || degradedCount > 0) ? 18 : 12,
        failoverSuccess,
        score,
        maturity
      };

      setMetrics(newMetrics);

      setHistory(prev => {
        const next = [...prev];
        if (next.length >= 25) next.shift();
        next.push({
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
          cpu: avgCpu,
          memory: avgMem,
          latency: avgLatency,
          errorRate: avgErrorRate,
          availability,
          score
        });
        return next;
      });
    };

    const interval = setInterval(runSimulationStep, 2000);
    return () => clearInterval(interval);
  }, [autoRefresh]);

  // Active fault countdown & healing
  useEffect(() => {
    const timer = setInterval(() => {
      setActiveFaults(prevFaults => {
        const now = Date.now();
        const updated: ActiveFault[] = [];

        prevFaults.forEach(f => {
          const remainingSec = Math.ceil((f.endTime - now) / 1000);
          if (remainingSec <= 0) {
            healService(f.targetId);
          } else {
            updated.push({ ...f, remainingSec });
          }
        });

        return updated;
      });
    }, 1000);

    return () => clearInterval(timer);
  }, []);

  const healService = async (serviceId: string, backendAlreadyCleared = false) => {
    if (!isSimulation && !backendAlreadyCleared) {
      try {
        const response = await fetch('http://localhost:3010/api/resilience/heal', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ serviceId })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || `Recovery failed (${response.status}).`);
      } catch (error) {
        window.alert(error instanceof Error ? error.message : 'Could not clear the service fault.');
        return;
      }
    }

    if (serviceId === 'all') {
      setServices(prev => prev.map(s => ({ ...s, status: 'ONLINE', faultType: null })));
      setActiveFaults([]);
      logActivity('HEAL', 'Full Cluster Healed', 'Cleared all active chaos experiments. All microservices online.', 'success');
    } else {
      setServices(prev => prev.map(s => {
        if (s.id === serviceId) {
          return { ...s, status: 'ONLINE', faultType: null };
        }
        return s;
      }));
      logActivity('HEAL', `Service Recovered`, `Restored service '${serviceId}' to ONLINE health state.`, 'success');
    }

    setActiveChaosEvent(prev => {
      if (prev && (prev.targetId === serviceId || serviceId === 'all')) {
        return null;
      }
      return prev;
    });
  };

  const injectChaosFault = async (
    fType: string, 
    target = 'gateway', 
    duration = 15, 
    latencyMs = 2500, 
    errorRate = 35,
    engine: 'Docker Compose' | 'Chaos Mesh' = 'Docker Compose'
  ) => {
    const faultMeta = mockFaultTypes.find(f => f.id === fType) || mockFaultTypes[0];
    const now = Date.now();
    const endTime = now + duration * 1000;

    if (!isSimulation) {
      try {
        const resp = await fetch('http://localhost:3010/api/chaos/inject', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ serviceId: target, faultType: fType, duration, latencyMs, errorRate, engine })
        });
        const result = await resp.json();
        if (!resp.ok) throw new Error(result.error || `Fault injection failed (${resp.status}).`);
        const event = result.event;
        setActiveFaults(prev => [...prev.filter(fault => fault.targetId !== target), {
          id: `${target}-${fType}-${now}`,
          targetId: target,
          faultType: fType,
          faultName: faultMeta.name,
          badgeClass: faultMeta.badgeClass,
          duration,
          endTime,
          remainingSec: duration
        }]);
        setActiveChaosEvent({
          service: event.serviceName,
          targetId: event.serviceId,
          time: new Date(event.injectedAt).toLocaleTimeString(),
          type: event.faultType,
          status: event.status,
          engine: event.engine,
          experimentName: event.experimentName,
          latencyMs: event.latencyMs,
          errorRatePercent: event.errorRatePercent,
          kubernetesLogs: event.kubernetesLogs,
          metricsSnapshot: event.metricsSnapshot,
          selfHealingValidation: event.selfHealingValidation
        });
        logActivity('INJECT', `${engine}: ${faultMeta.name}`, `Target: ${event.serviceName} | Duration: ${duration}s`, 'danger');
      } catch (error) {
        window.alert(error instanceof Error ? error.message : 'Could not inject the fault.');
      }
      return;
    }

    logActivity('INJECT', `Chaos Mesh: ${faultMeta.name}`, `Target: ${target === 'all' ? 'Cluster Wide' : target} | Duration: ${duration}s`, 'danger');

    const newFaultObj: ActiveFault = {
      id: `${target}-${fType}-${now}`,
      targetId: target,
      faultType: fType,
      faultName: faultMeta.name,
      badgeClass: faultMeta.badgeClass,
      duration,
      endTime,
      remainingSec: duration
    };

    setActiveFaults(prev => [...prev.filter(f => f.targetId !== target || target === 'all'), newFaultObj]);

    const initialLogs: KubernetesChaosLog[] = [
      {
        timestamp: new Date().toLocaleTimeString(),
        level: 'INFO',
        source: 'Chaos Mesh',
        message: `[Chaos Mesh] Initializing ${faultMeta.name} experiment on '${target}'. Scheduled duration: ${duration}s`
      },
      {
        timestamp: new Date().toLocaleTimeString(),
        level: 'INFO',
        source: 'Chaos Mesh',
        message: `[Host Monitor] Baseline: CPU ${metrics.cpu}%, RAM ${metrics.memory}%, Latency ${metrics.latency}ms, Error Rate ${metrics.errorRate}%`
      }
    ];

    setActiveChaosEvent({
      service: target === 'all' ? 'All Microservices' : services.find(s => s.id === target)?.name || target,
      targetId: target,
      time: new Date().toLocaleTimeString(),
      type: faultMeta.name,
      status: `Executing via ${engine}: ${faultMeta.name}`,
      engine,
      experimentName: `${fType.toLowerCase().replace(/_/g, '-')}-${target}-exp`,
      kubernetesLogs: initialLogs,
      metricsSnapshot: {
        preChaosAvailability: metrics.availability,
        postChaosAvailability: Math.max(75, metrics.availability - 15),
        errorRateSpike: errorRate
      },
      selfHealingValidation: {
        podRestarted: false,
        replicaReplaced: false,
        hpaTriggered: fType === 'HIGH_CPU' || fType === 'HIGH_MEMORY',
        circuitBreakerTripped: fType === 'API_ERROR' || fType === 'LATENCY',
        validationStatus: 'VALIDATING'
      }
    });

    if (!isSimulation) {
      try {
        const resp = await fetch('http://localhost:3010/api/chaos/inject', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ 
            serviceId: target, 
            faultType: fType, 
            duration, 
            latencyMs, 
            errorRate,
            engine
          })
        });
        if (resp.ok) {
          const resData = await resp.json();
          if (resData.event) {
            setActiveChaosEvent({
              service: resData.event.serviceName,
              targetId: resData.event.serviceId,
              time: new Date(resData.event.injectedAt).toLocaleTimeString(),
              type: resData.event.faultType,
              status: resData.event.status,
              engine: resData.event.engine,
              experimentName: resData.event.experimentName,
              latencyMs: resData.event.latencyMs,
              errorRatePercent: resData.event.errorRatePercent,
              kubernetesLogs: resData.event.kubernetesLogs,
              metricsSnapshot: resData.event.metricsSnapshot,
              selfHealingValidation: resData.event.selfHealingValidation
            });
          }
        }
      } catch (err) {
        console.error('Failed to trigger backend chaos:', err);
      }
    }

    if (fType === 'CASCADING_FAILURE' || target === 'all') {
      setServices(prev => prev.map(s => ({
        ...s,
        status: s.id === 'gateway' ? 'OFFLINE' : 'DEGRADED',
        faultType: s.id === 'gateway' ? 'SERVICE_DOWN' : 'API_ERROR',
        restarts: (s.restarts ?? 0) + 1
      })));
    } else {
      setServices(prev => prev.map(s => {
        if (s.id === target) {
          return {
            ...s,
            status: fType === 'SERVICE_DOWN' ? 'OFFLINE' : 'DEGRADED',
            faultType: fType,
            restarts: fType === 'SERVICE_DOWN' ? (s.restarts ?? 0) + 1 : s.restarts
          };
        }
        return s;
      }));
    }
  };

  const clearAllChaos = async () => {
    if (!isSimulation) {
      try {
        const response = await fetch('http://localhost:3010/api/chaos/clear', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' }
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || `Recovery failed (${response.status}).`);
      } catch (error) {
        window.alert(error instanceof Error ? error.message : 'Could not clear active faults.');
        return;
      }
    }

    await healService('all', !isSimulation);
    setActiveChaosEvent(null);
  };

  const resetMetrics = () => {
    setServices([]);
    setHistory(generateInitialHistory());
    setActiveChaosEvent(null);
    setActiveFaults([]);
    logActivity('SYSTEM', 'Telemetry System Reset', 'Reset all telemetry stream metrics and cluster service state to default baseline.', 'info');
  };

  const handleOpenAiPanel = async () => {
    setAiPanelOpen(true);
    setAiLoading(true);
    setAiError('');
    setAiRecommendations([]);
    setAiFallbackReason('');
    try {
      const response = await fetch('http://localhost:3010/api/resilience/insights', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `Insight request failed (${response.status}).`);
      setAiRecommendations(data.recommendations);
      setAiGeneratedAt(data.generatedAt || new Date().toISOString());
      setAiProviderUsed(data.provider || 'Gemini');
      setAiFallbackReason(data.fallbackReason || '');
      logActivity('AI_RECOMMEND', `${data.provider || 'Gemini'} AI Insights`, `Analysed the live engine snapshot and generated ${data.recommendations.length} recommendations.`, 'info');
    } catch (error) {
      setAiError(error instanceof Error ? error.message : 'Unable to generate Gemini insights.');
    } finally {
      setAiLoading(false);
    }
  };

  const downloadRScoreSummary = () => {
    const sortedHistory = [...history].sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp));
    const latestRecord = sortedHistory[0] ?? null;
    const exportedHistory = sortedHistory.slice(0, 500);
    const summaryRows: Array<Array<string | number>> = [
      ['R-SCORE  |  RESILIENCE SUMMARY REPORT'],
      ['Generated', new Date().toLocaleString()],
      [],
      ['CURRENT RESILIENCE SCORE', metrics.score, 'OUT OF 100'],
      ['Maturity level', metrics.maturity],
      ['History records included', `${exportedHistory.length} out of ${history.length} records`],
      [],
      ['CURRENT METRICS', 'MEASURED VALUE', 'TARGET'],
      ['Availability', metrics.availability, '≥ 99%'],
      ['CPU usage', metrics.cpu, '< 70%'],
      ['Memory usage', metrics.memory, '< 75%'],
      ['Error rate', metrics.errorRate, '< 1%'],
      ['Restarts', metrics.restarts, '< 2'],
      ['Mean time to recovery', metrics.mttr, '≤ 15 seconds'],
      ['Latency', metrics.latency, '< 50 ms'],
      ['Failover success', metrics.failoverSuccess, '100%'],
      [],
      ['LATEST SAVED R-SCORE RECORD'],
      ...(latestRecord ? [
        ['Recorded at', new Date(latestRecord.timestamp).toLocaleString()],
        ['R-Score', latestRecord.score],
        ['Availability (%)', latestRecord.availability],
        ['CPU (%)', latestRecord.cpu],
        ['Memory (%)', latestRecord.memory],
        ['Error rate (%)', latestRecord.errorRate],
        ['Latency (ms)', latestRecord.latency]
      ] : [['No saved history record available']]),
      [],
      ['Report note', `History sheet contains the ${exportedHistory.length} latest records, sorted newest first, out of ${history.length} total records.`]
    ];
    const summarySheet = XLSX.utils.aoa_to_sheet(summaryRows);
    summarySheet['!cols'] = [{ wch: 38 }, { wch: 24 }, { wch: 20 }];
    summarySheet['!rows'] = [{ hpt: 30 }];
    summarySheet['!merges'] = [
      XLSX.utils.decode_range('A1:C1'),
      XLSX.utils.decode_range('A4:C4'),
      XLSX.utils.decode_range('A7:C7'),
      XLSX.utils.decode_range('A17:C17'),
      XLSX.utils.decode_range(`A${summaryRows.length}:C${summaryRows.length}`)
    ];
    summarySheet['!autofilter'] = { ref: 'A7:C15' };

    const historyRows: Array<Array<string | number>> = [
      ['R-SCORE HISTORY  |  NEWEST RECORDS FIRST'],
      [`Showing ${exportedHistory.length} out of ${history.length} records`],
      [],
      ['Timestamp', 'R-Score', 'Availability (%)', 'CPU (%)', 'Memory (%)', 'Error rate (%)', 'Latency (ms)'],
      ...exportedHistory.map(point => [point.timestamp, point.score, point.availability, point.cpu, point.memory, point.errorRate, point.latency])
    ];
    const historySheet = XLSX.utils.aoa_to_sheet(historyRows);
    historySheet['!cols'] = [
      { wch: 28 }, { wch: 12 }, { wch: 19 }, { wch: 12 }, { wch: 14 }, { wch: 16 }, { wch: 14 }
    ];
    historySheet['!merges'] = [
      XLSX.utils.decode_range('A1:G1'),
      XLSX.utils.decode_range('A2:G2')
    ];
    if (exportedHistory.length > 0) {
      historySheet['!autofilter'] = { ref: `A4:G${4 + exportedHistory.length}` };
    }

    const styleCell = (sheet: XLSX.WorkSheet, address: string, style: Record<string, unknown>) => {
      if (sheet[address]) sheet[address].s = style;
    };
    const titleStyle = { font: { bold: true, color: { rgb: 'FFFFFF' }, sz: 16 }, fill: { fgColor: { rgb: '14243A' } }, alignment: { vertical: 'center' } };
    const sectionStyle = { font: { bold: true, color: { rgb: 'FFFFFF' } }, fill: { fgColor: { rgb: '2563EB' } } };
    const headerStyle = { font: { bold: true, color: { rgb: 'FFFFFF' } }, fill: { fgColor: { rgb: '334155' } }, alignment: { vertical: 'center', wrapText: true } };
    const labelStyle = { font: { bold: true, color: { rgb: '1E293B' } } };
    styleCell(summarySheet, 'A1', titleStyle);
    styleCell(summarySheet, 'A4', { ...titleStyle, font: { ...titleStyle.font, sz: 14 } });
    for (const address of ['A8', 'A18']) styleCell(summarySheet, address, sectionStyle);
    for (const address of ['A8', 'B8', 'C8']) styleCell(summarySheet, address, headerStyle);
    for (let row = 9; row <= 16; row += 1) styleCell(summarySheet, `A${row}`, labelStyle);
    for (let row = 19; row <= summaryRows.length; row += 1) styleCell(summarySheet, `A${row}`, labelStyle);
    if (latestRecord) {
      const latestScoreColor = latestRecord.score >= 87.5 ? '16A34A' : latestRecord.score >= 50 ? 'D97706' : 'DC2626';
      styleCell(summarySheet, 'B20', { font: { bold: true, color: { rgb: 'FFFFFF' }, sz: 14 }, fill: { fgColor: { rgb: latestScoreColor } }, alignment: { horizontal: 'center' } });
    }
    styleCell(historySheet, 'A1', titleStyle);
    styleCell(historySheet, 'A2', { font: { bold: true, color: { rgb: '1D4ED8' } } });
    for (const address of ['A4', 'B4', 'C4', 'D4', 'E4', 'F4', 'G4']) styleCell(historySheet, address, headerStyle);
    exportedHistory.forEach((point, index) => {
      const row = index + 5;
      const scoreColor = point.score >= 87.5 ? '16A34A' : point.score >= 50 ? 'D97706' : 'DC2626';
      styleCell(historySheet, `B${row}`, {
        font: { bold: true, color: { rgb: 'FFFFFF' } },
        fill: { fgColor: { rgb: scoreColor } },
        alignment: { horizontal: 'center' }
      });
    });

    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, summarySheet, 'Summary');
    XLSX.utils.book_append_sheet(workbook, historySheet, 'R-Score History');
    XLSX.writeFile(workbook, `r-score-summary-${new Date().toISOString().slice(0, 10)}.xlsx`);
  };

  const getScoreColor = (score: number) => {
    if (score >= 87.5) return 'color-success';
    if (score >= 50) return 'color-warning';
    return 'color-danger';
  };

  const getMaturityBadge = (maturity: string) => {
    switch (maturity) {
      case 'Optimized': return 'badge-optimized';
      case 'Mature': return 'badge-mature';
      case 'Developing': return 'badge-developing';
      default: return 'badge-initial';
    }
  };

  const filteredActivities = activities.filter(act => {
    if (activityFilter === 'INJECT') return act.type === 'INJECT';
    if (activityFilter === 'HEAL') return act.type === 'HEAL';
    if (activityFilter === 'ALERT') return act.type === 'RULE_ALERT';
    return true;
  });

  return (
    <div className="ft-dashboard-scope">
      {/* Top Bar Header */}
      <header className="app-header">
        <div className="header-brand">
          <Shield className="brand-icon" size={28} />
          <div>
            <h1>RESILIENCE SHIELD AI</h1>
            <p className="subtitle">Real-Time Chaos Engineering &amp; Fault Tolerance Platform</p>
          </div>
        </div>

        <div className="header-controls">
          {isSimulation ? (
            <span className="mode-badge simulation">
              <Zap size={14} className="pulse-icon" /> SIMULATION MODE (Mock Telemetry Active)
            </span>
          ) : (
            <span className="mode-badge live" style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
              <Activity size={14} className="pulse-icon" />
              <span>
                LIVE HOST: {deviceHardware?.hostname || 'Current Device'} ({deviceHardware?.cpuCores ? `${deviceHardware.cpuCores} Cores` : '8 Cores'} · {deviceHardware?.totalMemoryGB ? `${deviceHardware.totalMemoryGB}GB RAM` : '16GB RAM'})
              </span>
            </span>
          )}
          <button className="btn-icon" onClick={resetMetrics} title="Reset All Metrics">
            <RotateCcw size={16} />
          </button>
          <button 
            className={`btn-icon ${autoRefresh ? 'active' : ''}`} 
            onClick={() => setAutoRefresh(!autoRefresh)}
            title={autoRefresh ? "Pause stream" : "Resume stream"}
          >
            <RefreshCw size={16} className={autoRefresh ? 'spinning' : ''} />
          </button>

          <button
            className="btn-ai-recommend"
            onClick={downloadRScoreSummary}
            title="Download the current R-Score and history as a CSV summary report"
          >
            <Download size={16} />
            <span>R-Score Report</span>
          </button>

          <button
            id="ai-recommendations-btn"
            className="btn-ai-recommend"
            onClick={handleOpenAiPanel}
            title="Get AI Recommendations"
          >
            <Sparkles size={16} className="ai-sparkle-icon" />
            <span>AI Insights</span>
          </button>
        </div>
      </header>

      {/* Subheader Navigation Tabs */}
      {!standaloneChaos && <div className="view-mode-tabs-bar">
        <button 
          className={`view-mode-tab ${mainViewMode === 'overview' ? 'active' : ''}`}
          onClick={() => setMainViewMode('overview')}
        >
          <Shield size={15} />
          <span>Resilience &amp; Health Overview</span>
        </button>
        <button 
          className={`view-mode-tab ${mainViewMode === 'telemetry' ? 'active' : ''}`}
          onClick={() => setMainViewMode('telemetry')}
        >
          <TrendingUp size={15} className="text-primary" />
          <span>Historical Telemetry Trends</span>
        </button>
      </div>}

      {/* Section 2: Telemetry Data Sources Pipeline Bar */}
      {/* <div className="telemetry-pipeline-bar">
        <span className="pipeline-title"><Radio size={13} style={{ display: 'inline', verticalAlign: 'middle' }} /> Telemetry Pipeline:</span>
        {mockTelemetrySources.map(ts => (
          <div key={ts.name} className="pipeline-badge" title={`${ts.name} (${ts.category})`}>
            <span className="pipeline-dot"></span>
            <strong>{ts.name}</strong>
            <span style={{ fontSize: '10px', opacity: 0.7 }}>({ts.category})</span>
          </div>
        ))}
      </div> */}

      {/* Main Content Area - Render Only Active View Mode */}
      <main className="dashboard-grid">
        {/* VIEW MODE 1: Resilience Overview */}
        {mainViewMode === 'overview' && (
          <ResilienceOverview 
            metrics={metrics}
            kubernetesValidation={kubernetesValidation}
            kubernetesConnected={kubernetesConnected}
            aiPrediction={aiPrediction}
            activeFaults={activeFaults}
            activeChaosEvent={activeChaosEvent}
            coreProductConnected={coreProductConnected}
            services={services}
            activities={activities}
            activityFilter={activityFilter}
            filteredActivities={filteredActivities}
            setActivityFilter={setActivityFilter}
            setActivities={setActivities}
            clearAllChaos={clearAllChaos}
            healService={healService}
          />
        )}

        {/* VIEW MODE 2: Historical Telemetry Trends */}
        {mainViewMode === 'telemetry' && (
          <TelemetryTrends history={history} />
        )}

        {/* VIEW MODE 3: Chaos Engineering Fault Injection Suite */}
        {mainViewMode === 'chaos' && (
          <ChaosEngineeringSuite
            services={services}
            activeFaults={activeFaults}
            activeChaosEvent={activeChaosEvent}
            coreProductConnected={coreProductConnected}
            kubernetesValidation={kubernetesValidation}
            kubernetesConnected={kubernetesConnected}
            cardSettings={cardSettings}
            onInjectFault={injectChaosFault}
            onHealService={healService}
            onClearAllChaos={clearAllChaos}
            onUpdateCardSetting={updateCardSetting}
          />
        )}
      </main>

      {/* Footer */}
      <footer className="app-footer-bar">
        <p>© 2026 Resilience Shield Engine. Real-Time Fault Tolerance Assessment &amp; Chaos Engineering Studio.</p>
        <div className="db-sync-info">
          <Database size={12} />
          <span>Synced with Resilience Assessment Engine</span>
        </div>
      </footer>

      {/* AI Recommendations Slide-in Drawer */}
      {aiPanelOpen && (
        <div className="ai-panel-overlay" onClick={() => setAiPanelOpen(false)}>
          <div className="ai-panel" onClick={e => e.stopPropagation()}>
            <div className="ai-panel-header">
              <div className="ai-panel-title">
                <Brain size={20} className="ai-brain-icon" />
                <div>
                  <h2>AI Resilience Advisor</h2>
                  <p>Analysis of the latest resilience engine telemetry</p>
                </div>
              </div>
              <button className="ai-close-btn" onClick={() => setAiPanelOpen(false)}>
                <X size={18} />
              </button>
            </div>

            <div className="ai-panel-body">
              {aiLoading ? (
                <div className="ai-loading">
                  <div className="ai-loading-orb"></div>
                  <p>Generating recommendations from live system metrics...</p>
                </div>
              ) : aiError ? (
                <div className="ai-loading">
                  <p>{aiError}</p>
                  <span>Check that the resilience backend is running and its Gemini settings are configured.</span>
                </div>
              ) : (
                <div className="ai-recs-list">
                  {aiFallbackReason && <p className="ai-rec-detail">{aiProviderUsed} provided these recommendations.</p>}
                  {aiRecommendations.map((rec, i) => {
                    return (
                      <div key={i} className={`ai-rec-card ai-rec-${rec.level}`}>
                        <div className="ai-rec-header">
                          <Brain size={16} className="ai-rec-icon" />
                          <strong>{rec.title}</strong>
                          <span className={`ai-rec-badge ai-badge-${rec.level}`}>
                            {rec.level.toUpperCase()}
                          </span>
                        </div>
                        <p className="ai-rec-detail">{rec.detail}</p>
                        <div className="ai-rec-action">
                          <Sparkles size={11} />
                          <span>{rec.action}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="ai-panel-footer">
              <button className="btn-ai-refresh" onClick={handleOpenAiPanel}>
                <RefreshCw size={13} /> Refresh Analysis
              </button>
              <span>{aiGeneratedAt ? `${aiProviderUsed} snapshot ${new Date(aiGeneratedAt).toLocaleTimeString()}` : 'Uses a fresh engine snapshot'}</span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
