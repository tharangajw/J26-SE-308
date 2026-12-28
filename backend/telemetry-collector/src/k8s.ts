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
  }>();

  constructor(endpoint: string = 'http://localhost:8001') {
    this.endpoint = endpoint;
    this.dockerCollector = new DockerCollector();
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

  /**
   * Queries real Kubernetes API for deployment replica status, HPA scaling events, pod uptime,
   * and per-service container resource limits (CPU millicores & Memory MB).
   * If Kubernetes API is unreachable, falls back to live Docker Engine container inspection.
   */
  public async fetchClusterState(serviceId: string): Promise<K8sClusterState> {
    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 800);
      const url = `${this.endpoint}/apis/apps/v1/namespaces/default/deployments/${serviceId}`;
      const response = await fetch(url, { signal: controller.signal });
      clearTimeout(timeoutId);

      if (response.ok) {
        const data = await response.json();
        const replicas = Number(data.status?.replicas ?? 1);
        const readyReplicas = Number(data.status?.readyReplicas ?? 0);
        const previous = this.observedScalingState.get(serviceId);
        let hpaTriggerEvents = previous?.hpaTriggerEvents ?? 0;
        let pendingSince = previous?.pendingSince ?? null;
        let podSpinUpLagSec = previous?.lastSpinUpLagSec ?? 0;

        if (previous && replicas !== previous.desiredReplicas) {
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
          hpaTriggerEvents,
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
