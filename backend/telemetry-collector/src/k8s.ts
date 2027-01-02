import fs from 'node:fs';
import { K8sClusterState } from './types.js';
import { DockerCollector } from './docker.js';

export class K8sCollector {
  private endpoint: string;
  private dockerCollector: DockerCollector;
  private observedScalingState = new Map<string, {
    desiredReplicas: number;
    readyReplicas: number;
    hpaTriggerEvents: number;
    pendingSince: number | null;
    lastSpinUpLagSec: number;
    lastScaleTime: string | null;
  }>();

  constructor(endpoint: string = 'http://localhost:8001') {
    this.endpoint = endpoint;
    this.dockerCollector = new DockerCollector();
  }

  private getAuthHeaders(): Record<string, string> {
    const envToken = process.env.KUBERNETES_BEARER_TOKEN?.trim();
    if (envToken) {
      return { Authorization: `Bearer ${envToken}` };
    }
    const saTokenPath = '/var/run/secrets/kubernetes.io/serviceaccount/token';
    try {
      if (fs.existsSync(saTokenPath)) {
        const token = fs.readFileSync(saTokenPath, 'utf-8').trim();
        if (token) return { Authorization: `Bearer ${token}` };
      }
    } catch {
      // ignore unreadable token file
    }
    return {};
  }

  private static parseCpuLimitMillicores(raw: unknown): number {
    if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) return raw;
    if (typeof raw !== 'string') return 0;
    const trimmed = raw.trim();
    if (!trimmed) return 0;
    if (trimmed.endsWith('m')) {
      const v = parseFloat(trimmed.slice(0, -1));
      return Number.isFinite(v) && v > 0 ? v : 0;
    }
    const cores = parseFloat(trimmed);
    return Number.isFinite(cores) && cores > 0 ? cores * 1000 : 0;
  }

  private static parseMemoryLimitMB(raw: unknown): number {
    if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) return raw;
    if (typeof raw !== 'string') return 0;
    const trimmed = raw.trim();
    if (!trimmed) return 0;
    if (trimmed.endsWith('Gi')) {
      const v = parseFloat(trimmed.slice(0, -2));
      return Number.isFinite(v) && v > 0 ? v * 1024 : 0;
    }
    if (trimmed.endsWith('Mi')) {
      const v = parseFloat(trimmed.slice(0, -2));
      return Number.isFinite(v) && v > 0 ? v : 0;
    }
    if (trimmed.endsWith('Ki')) {
      const v = parseFloat(trimmed.slice(0, -2));
      return Number.isFinite(v) && v > 0 ? v / 1024 : 0;
    }
    const bytes = parseFloat(trimmed);
    return Number.isFinite(bytes) && bytes > 0 ? bytes / (1024 * 1024) : 0;
  }

  private async fetchDeploymentHpaStatus(
    namespace: string,
    serviceId: string
  ): Promise<{
    configured: boolean;
    minReplicas?: number;
    maxReplicas?: number;
    desiredReplicas?: number;
    currentReplicas?: number;
    lastScaleTime?: string | null;
  }> {
    const headers = this.getAuthHeaders();
    const candidateUrls = [
      `${this.endpoint}/apis/autoscaling/v2/namespaces/${namespace}/horizontalpodautoscalers`,
      `${this.endpoint}/apis/autoscaling/v1/namespaces/${namespace}/horizontalpodautoscalers`,
    ];
    for (const hpaUrl of candidateUrls) {
      try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 500);
        const res = await fetch(hpaUrl, { signal: controller.signal, headers });
        clearTimeout(timeoutId);
        if (!res.ok) continue;

        const body: any = await res.json();
        const items: any[] = Array.isArray(body?.items) ? body.items : [];
        const matched = items.find(
          (item) =>
            String(item?.spec?.scaleTargetRef?.name ?? '').toLowerCase() === serviceId.toLowerCase() ||
            String(item?.metadata?.name ?? '').toLowerCase() === serviceId.toLowerCase()
        );
        if (matched) {
          const minReplicas = Number(matched.spec?.minReplicas);
          const maxReplicas = Number(matched.spec?.maxReplicas);
          const desiredReplicas = Number(matched.status?.desiredReplicas);
          const currentReplicas = Number(matched.status?.currentReplicas);
          const lastScaleTime =
            typeof matched.status?.lastScaleTime === 'string' ? matched.status.lastScaleTime : null;
          return {
            configured: true,
            ...(Number.isFinite(minReplicas) && minReplicas > 0 ? { minReplicas } : {}),
            ...(Number.isFinite(maxReplicas) && maxReplicas > 0 ? { maxReplicas } : {}),
            ...(Number.isFinite(desiredReplicas) && desiredReplicas >= 0 ? { desiredReplicas } : {}),
            ...(Number.isFinite(currentReplicas) && currentReplicas >= 0 ? { currentReplicas } : {}),
            lastScaleTime,
          };
        }
        return { configured: false };
      } catch {
        // try next autoscaling API version
      }
    }
    return { configured: false };
  }

  private async fetchDeploymentRestartCount(
    namespace: string,
    serviceId: string,
    matchLabels?: Record<string, string>
  ): Promise<number> {
    const headers = this.getAuthHeaders();
    const selectorPairs =
      matchLabels && typeof matchLabels === 'object'
        ? Object.entries(matchLabels)
            .filter(([k, v]) => Boolean(k) && typeof v === 'string' && v.length > 0)
            .map(([k, v]) => `${k}=${v}`)
        : [];
    const selectorQuery =
      selectorPairs.length > 0
        ? `?labelSelector=${encodeURIComponent(selectorPairs.join(','))}`
        : '';
    const podsUrl = `${this.endpoint}/api/v1/namespaces/${namespace}/pods${selectorQuery}`;
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 500);
      const res = await fetch(podsUrl, { signal: controller.signal, headers });
      clearTimeout(timeoutId);
      if (!res.ok) return 0;

      const body: any = await res.json();
      const items: any[] = Array.isArray(body?.items) ? body.items : [];
      const svcLower = serviceId.toLowerCase();
      let totalRestarts = 0;
      for (const pod of items) {
        if (selectorPairs.length === 0) {
          const podName = String(pod?.metadata?.name ?? '').toLowerCase();
          if (podName !== svcLower && !podName.startsWith(`${svcLower}-`)) {
            continue;
          }
        }
        const statuses: any[] = [
          ...(Array.isArray(pod?.status?.containerStatuses) ? pod.status.containerStatuses : []),
          ...(Array.isArray(pod?.status?.initContainerStatuses) ? pod.status.initContainerStatuses : []),
        ];
        for (const st of statuses) {
          const rc = Number(st?.restartCount ?? 0);
          if (Number.isFinite(rc) && rc > 0) {
            totalRestarts += rc;
          }
        }
      }
      return totalRestarts;
    } catch {
      return 0;
    }
  }

  /**
   * Queries real Kubernetes API for deployment replica status, HPA configuration/events, pod uptime,
   * actual pod restart counts, and per-service container resource limits (CPU millicores & Memory MB).
   * If Kubernetes API is unreachable, falls back to live Docker Engine container inspection.
   */
  public async fetchClusterState(serviceId: string): Promise<K8sClusterState> {
    const namespace = process.env.KUBERNETES_NAMESPACE?.trim() || 'default';
    const headers = this.getAuthHeaders();
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 800);
      const url = `${this.endpoint}/apis/apps/v1/namespaces/${namespace}/deployments/${serviceId}`;
      const response = await fetch(url, { signal: controller.signal, headers });
      clearTimeout(timeoutId);

      if (response.ok) {
        const data = await response.json();
        const [hpaInfo, restartCount] = await Promise.all([
          this.fetchDeploymentHpaStatus(namespace, serviceId),
          this.fetchDeploymentRestartCount(namespace, serviceId, data.spec?.selector?.matchLabels),
        ]);
        const replicas = Number(
          hpaInfo.desiredReplicas !== undefined ? hpaInfo.desiredReplicas : (data.status?.replicas ?? 1)
        );
        const readyReplicas = Number(data.status?.readyReplicas ?? hpaInfo.currentReplicas ?? 0);
        const previous = this.observedScalingState.get(serviceId);
        let hpaTriggerEvents = previous?.hpaTriggerEvents ?? 0;
        let pendingSince = previous?.pendingSince ?? null;
        let podSpinUpLagSec = previous?.lastSpinUpLagSec ?? 0;
        const currLastScaleTime = hpaInfo.lastScaleTime ?? null;

        const scaleTimeChanged = Boolean(
          hpaInfo.configured &&
          currLastScaleTime &&
          previous?.lastScaleTime &&
          currLastScaleTime !== previous.lastScaleTime
        );
        if (hpaInfo.configured && ((previous && replicas !== previous.desiredReplicas) || scaleTimeChanged)) {
          hpaTriggerEvents += 1;
          pendingSince = Date.now();
        }
        if (pendingSince !== null && readyReplicas >= replicas) {
          podSpinUpLagSec = parseFloat(((Date.now() - pendingSince) / 1000).toFixed(2));
          pendingSince = null;
        }

        this.observedScalingState.set(serviceId, {
          desiredReplicas: replicas,
          readyReplicas,
          hpaTriggerEvents,
          pendingSince,
          lastSpinUpLagSec: podSpinUpLagSec,
          lastScaleTime: currLastScaleTime ?? previous?.lastScaleTime ?? null,
        });

        const creationTs = data.metadata?.creationTimestamp ? Date.parse(data.metadata.creationTimestamp) : NaN;
        const conditions: any[] = Array.isArray(data.status?.conditions) ? data.status.conditions : [];
        const availableCond = conditions.find((c) => c.type === 'Available' || c.type === 'Progressing');
        const transitionTs = availableCond?.lastTransitionTime ? Date.parse(availableCond.lastTransitionTime) : creationTs;

        let uptimeSeconds = 0;
        if (Number.isFinite(transitionTs) && transitionTs > 0) {
          uptimeSeconds = Math.max(0, Math.round((Date.now() - transitionTs) / 1000));
        } else if (Number.isFinite(creationTs) && creationTs > 0) {
          uptimeSeconds = Math.max(0, Math.round((Date.now() - creationTs) / 1000));
        }

        if (
          podSpinUpLagSec === 0 &&
          Number.isFinite(creationTs) &&
          Number.isFinite(transitionTs) &&
          transitionTs >= creationTs
        ) {
          podSpinUpLagSec = parseFloat(Math.min(120, (transitionTs - creationTs) / 1000).toFixed(2));
        }

        const containers: any[] = Array.isArray(data.spec?.template?.spec?.containers)
          ? data.spec.template.spec.containers
          : [];
        let cpuLimitMillicores = 0;
        let memoryLimitMB = 0;
        for (const container of containers) {
          cpuLimitMillicores += K8sCollector.parseCpuLimitMillicores(container?.resources?.limits?.cpu);
          memoryLimitMB += K8sCollector.parseMemoryLimitMB(container?.resources?.limits?.memory);
        }

        return {
          podReplicaCount: readyReplicas > 0 ? readyReplicas : replicas,
          hpaTriggerEvents: hpaInfo.configured ? hpaTriggerEvents : 0,
          restartCount,
          orchestrator: 'kubernetes',
          hpaConfigured: hpaInfo.configured,
          ...(hpaInfo.minReplicas !== undefined ? { hpaMinReplicas: hpaInfo.minReplicas } : {}),
          ...(hpaInfo.maxReplicas !== undefined ? { hpaMaxReplicas: hpaInfo.maxReplicas } : {}),
          podSpinUpLagSec,
          uptimeSeconds,
          ...(cpuLimitMillicores > 0 ? { cpuLimitMillicores: parseFloat(cpuLimitMillicores.toFixed(2)) } : {}),
          ...(memoryLimitMB > 0 ? { memoryLimitMB: parseFloat(memoryLimitMB.toFixed(2)) } : {}),
        };
      }
    } catch {
      // K8s API unreachable — fall back to live Docker container lifecycle state
    }

    const dockerState = await this.dockerCollector.getContainerLifecycleState(serviceId);
    if (dockerState) {
      return dockerState;
    }

    throw new Error(`Failed to fetch K8s or Docker lifecycle state for ${serviceId}`);
  }
}
