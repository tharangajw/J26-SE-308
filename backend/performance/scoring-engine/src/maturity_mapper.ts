import { MaturityTier } from './types';

// Canonical Maturity Tier cutoffs shared across Python engine, server.py, README, and TS scoring engine.
export const MATURITY_TIER_THRESHOLDS = {
  optimized: 85.0,
  mature: 70.0,
  developing: 50.0,
} as const;

// Utility mapper that translates composite numerical scores into standardized
// software engineering maturity classifications for executive dashboards.
export class MaturityTierMapper {
  // Maps a 0-100 score into one of four tiers: Initial (<50),
  // Developing (50-69.9), Mature (70-84.9), or Optimized (>=85).
  public static mapScoreToTier(pScore: number): MaturityTier {
    if (pScore >= MATURITY_TIER_THRESHOLDS.optimized) return 'Optimized';
    if (pScore >= MATURITY_TIER_THRESHOLDS.mature) return 'Mature';
    if (pScore >= MATURITY_TIER_THRESHOLDS.developing) return 'Developing';
    return 'Initial';
  }
}
