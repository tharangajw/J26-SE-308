// Shared polling context keeps dashboard views on one live telemetry snapshot.
import React, { createContext, useContext, useState, useEffect } from 'react';
import { TelemetryService } from '../services/telemetry';
import type { TelemetryData } from '../services/telemetry';

export interface HistoryRecord {
  date: string;
  oscore: number;
  cci: number;
  metrics: number;
  traces: number;
  logs: number;
  blindSpots: number;
  errorRate: number | null;
  latency: number | null;
  status: string;
}

interface TelemetryContextProps {
  telemetry: TelemetryData | null;
  oScore: number;
  cciIndex: number;
  history: HistoryRecord[];
  calculation: TelemetryData['calculation'] | null;
}

const TelemetryContext = createContext<TelemetryContextProps | undefined>(undefined);

export const TelemetryProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  // Store the latest API snapshot and the calculated values used by dashboard components.
  const [telemetry, setTelemetry] = useState<TelemetryData | null>(null);
  const [oScore, setOScore] = useState<number>(0);
  const [cciIndex, setCciIndex] = useState<number>(0);
  const [history, setHistory] = useState<HistoryRecord[]>([]);
  const [calculation, setCalculation] = useState<TelemetryData['calculation'] | null>(null);

  useEffect(() => {
    // Prevent state updates after the provider has unmounted.
    let disposed = false;
    // Avoid overlapping requests when a refresh takes longer than the polling interval.
    let requestInFlight = false;
    const fetchData = async () => {
      if (disposed || requestInFlight) return;
      requestInFlight = true;
      try {
        const data = await TelemetryService.getCombinedTelemetry();
        if (disposed) return;

        // Keep the raw snapshot and its derived dashboard values synchronized.
        setTelemetry(data);
        setOScore(data.calculation.oScore);
        setCciIndex(data.calculation.cciIndex);
        setCalculation(data.calculation);

        // Convert API history records into the format expected by chart components.
        setHistory(data.history.map(record => ({
          date: record.timestamp,
          oscore: record.oscore,
          cci: record.cci_index,
          metrics: data.calculation.scoreBreakdown.metricsCoverage,
          traces: data.calculation.scoreBreakdown.tracePropagation,
          logs: data.calculation.scoreBreakdown.logStructuralIntegrity,
          blindSpots: record.blind_spot_count,
          errorRate: data.traces.errorRate,
          latency: data.traces.latency,
          status: data.calculation.status,
        })));
      } catch (error) {
        // Keep the previous snapshot visible when a refresh fails.
        console.warn('Live observability refresh failed; retaining the last snapshot.', error);
      } finally {
        requestInFlight = false;
      }
    };
    
    // Fetch immediately, then refresh periodically.
    fetchData();
    // Aligned with Prometheus scrape_interval (30s) to avoid redundant polling & observer overhead.
    const interval = setInterval(fetchData, 30_000);
    return () => {
      // Stop pending updates and remove the polling timer when the provider unmounts.
      disposed = true;
      clearInterval(interval);
    };
  }, []);

  return (
    <TelemetryContext.Provider value={{ telemetry, oScore, cciIndex, history, calculation }}>
      {children}
    </TelemetryContext.Provider>
  );
};

export const useTelemetry = () => {
  const context = useContext(TelemetryContext);
  if (!context) {
    throw new Error('useTelemetry must be used within a TelemetryProvider');
  }
  return context;
};
