import {
  DEFAULT_PERFORMANCE_WEIGHTS,
  DEFAULT_SCALABILITY_WEIGHTS,
  PScoreEngineService,
  rollupPerfScale,
  ScalabilityEngineService,
  ScalabilityWeights,
  ScoringWeights,
} from '../src';

const assert = {
  equal<T>(actual: T, expected: T, message?: string): void {
    if (!Object.is(actual, expected)) {
      throw new Error(message ?? `Expected ${String(expected)}, got ${String(actual)}`);
    }
  },
  deepEqual<T>(actual: T, expected: T, message?: string): void {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a !== e) {
      throw new Error(message ?? `Expected ${e}, got ${a}`);
    }
  },
  throws(fn: () => unknown, pattern: RegExp, message?: string): void {
    let threw = false;
    try {
      fn();
    } catch (err) {
      threw = true;
      const msg = err instanceof Error ? err.message : String(err);
      if (!pattern.test(msg)) {
        throw new Error(message ?? `Expected error matching ${pattern}, got "${msg}"`);
      }
    }
    if (!threw) {
      throw new Error(message ?? `Expected function to throw matching ${pattern}`);
    }
  },
};

function runScalabilityAndPScoreTests() {
  const sEngine = new ScalabilityEngineService();
  const pEngine = new PScoreEngineService();

  // 1. All signals 0 -> 100, gateApplied = false
  const sZero = sEngine.calculateSScore({
    serviceId: 'auth-svc',
    scalingResponsivenessScore: 0,
    resourceElasticityScore: 0,
    scalingStabilityScore: 0,
  });
  assert.equal(sZero.sScore, 100);
  assert.equal(sZero.gateApplied, false);
  assert.equal(sZero.maturityTier, 'Optimized');

  const pZero = pEngine.calculatePScore({
    serviceId: 'auth-svc',
    driftScore: 0,
    fanOutScore: 0,
    throughputScore: 0,
    resourceScore: 0,
    anomalyScore: 0,
  });
  assert.equal(pZero.pScore, 100);
  assert.equal(pZero.gateApplied, false);
  assert.equal(pZero.maturityTier, 'Optimized');

  // 2. All signals 1 -> 0, gateApplied = true
  const sOne = sEngine.calculateSScore({
    serviceId: 'auth-svc',
    scalingResponsivenessScore: 1,
    resourceElasticityScore: 1,
    scalingStabilityScore: 1,
  });
  assert.equal(sOne.sScore, 0);
  assert.equal(sOne.gateApplied, true);
  assert.equal(sOne.maturityTier, 'Initial');

  const pOne = pEngine.calculatePScore({
    serviceId: 'auth-svc',
    driftScore: 1,
    fanOutScore: 1,
    throughputScore: 1,
    resourceScore: 1,
    anomalyScore: 1,
  });
  assert.equal(pOne.pScore, 0);
  assert.equal(pOne.gateApplied, true);
  assert.equal(pOne.maturityTier, 'Initial');

  // 3. One signal 1.0, others 0 -> capped at 50 with gateApplied = true
  const sGated = sEngine.calculateSScore({
    serviceId: 'orders-svc',
    scalingResponsivenessScore: 0,
    resourceElasticityScore: 1.0, // weight 0.30 -> raw score would be 70 without gate
    scalingStabilityScore: 0,
  });
  assert.equal(sGated.sScore, 50);
  assert.equal(sGated.gateApplied, true);
  assert.equal(sGated.maturityTier, 'Developing');
  assert.equal(sGated.componentPenalties.resourceElasticityPenaltyPts, 30);

  const pGated = pEngine.calculatePScore({
    serviceId: 'orders-svc',
    driftScore: 0,
    fanOutScore: 0,
    anomalyScore: 1.0, // weight 0.20 -> raw score would be 80 without gate
  });
  assert.equal(pGated.pScore, 50);
  assert.equal(pGated.gateApplied, true);
  assert.equal(pGated.componentScores.anomalyContribution, 20);

  // Boundary check: 0.79 should NOT trigger gate, 0.80 SHOULD trigger gate
  const sBelowGate = sEngine.calculateSScore({
    serviceId: 'orders-svc',
    scalingResponsivenessScore: 0,
    resourceElasticityScore: 0.79,
    scalingStabilityScore: 0,
  });
  assert.equal(sBelowGate.gateApplied, false);
  assert.equal(sBelowGate.sScore, 76.3);
  assert.equal(sBelowGate.maturityTier, 'Mature');

  const sAtGate = sEngine.calculateSScore({
    serviceId: 'orders-svc',
    scalingResponsivenessScore: 0,
    resourceElasticityScore: 0.8,
    scalingStabilityScore: 0,
  });
  assert.equal(sAtGate.gateApplied, true);
  assert.equal(sAtGate.sScore, 50);
  assert.equal(sAtGate.maturityTier, 'Developing');

  // 4. NaN / Infinity signals are treated as 1.0 (worst case)
  const sNaN = sEngine.calculateSScore({
    serviceId: 'billing-svc',
    scalingResponsivenessScore: Number.NaN,
    resourceElasticityScore: 0,
    scalingStabilityScore: 0,
  });
  assert.equal(sNaN.componentPenalties.scalingResponsivenessPenaltyPts, 35);
  assert.equal(sNaN.gateApplied, true);
  assert.equal(sNaN.sScore, 50);

  const pInf = pEngine.calculatePScore({
    serviceId: 'billing-svc',
    driftScore: 0,
    fanOutScore: Number.POSITIVE_INFINITY,
    throughputScore: 0,
    resourceScore: 0,
    anomalyScore: 0,
  });
  assert.equal(pInf.componentScores.fanOutContribution, 20);
  assert.equal(pInf.gateApplied, true);
  assert.equal(pInf.pScore, 50);

  // 5. Invalid weights throw (all zero, negative, NaN)
  assert.throws(
    () => new ScalabilityEngineService({ scalingResponsivenessWeight: 0, resourceElasticityWeight: 0, scalingStabilityWeight: 0 }),
    /Invalid scalability weights/
  );
  assert.throws(
    () => new ScalabilityEngineService({ scalingResponsivenessWeight: -1, resourceElasticityWeight: 1, scalingStabilityWeight: 1 }),
    /Invalid scalability weights/
  );
  assert.throws(
    () => new ScalabilityEngineService({ scalingResponsivenessWeight: Number.NaN, resourceElasticityWeight: 1, scalingStabilityWeight: 1 }),
    /Invalid scalability weights/
  );
  assert.throws(
    () => new PScoreEngineService({ latencyDriftWeight: 0, fanOutWeight: 0, anomalyWeight: 0 }),
    /Invalid performance weights/
  );
  assert.throws(
    () => new PScoreEngineService({ latencyDriftWeight: 1, fanOutWeight: -0.2, anomalyWeight: 0.2 }),
    /Invalid performance weights/
  );

  // 6. Weights {2, 2, 1} normalize to 0.4 / 0.4 / 0.2 & caller's object is unchanged
  const customSWeights: ScalabilityWeights = {
    scalingResponsivenessWeight: 2,
    resourceElasticityWeight: 2,
    scalingStabilityWeight: 1,
  };
  const customSEngine = new ScalabilityEngineService(customSWeights);
  assert.deepEqual(customSWeights, {
    scalingResponsivenessWeight: 2,
    resourceElasticityWeight: 2,
    scalingStabilityWeight: 1,
  });
  const normSRes = customSEngine.calculateSScore({
    serviceId: 'norm-svc',
    scalingResponsivenessScore: 0.5,
    resourceElasticityScore: 0.5,
    scalingStabilityScore: 0.5,
  });
  assert.deepEqual(normSRes.componentPenalties, {
    scalingResponsivenessPenaltyPts: 20,
    resourceElasticityPenaltyPts: 20,
    scalingStabilityPenaltyPts: 10,
  });
  assert.equal(normSRes.sScore, 50);

  const customPWeights: ScoringWeights = {
    latencyDriftWeight: 2,
    fanOutWeight: 2,
    anomalyWeight: 1,
  };
  const customPEngine = new PScoreEngineService(customPWeights);
  assert.deepEqual(customPWeights, {
    latencyDriftWeight: 2,
    fanOutWeight: 2,
    anomalyWeight: 1,
  });
  const normPRes = customPEngine.calculatePScore({
    serviceId: 'norm-svc',
    driftScore: 0.5,
    fanOutScore: 0.5,
    anomalyScore: 0.5,
  });
  assert.deepEqual(normPRes.componentScores, {
    latencyDriftContribution: 20,
    fanOutContribution: 20,
    throughputContribution: 0,
    resourceContribution: 0,
    anomalyContribution: 10,
  });
  assert.equal(normPRes.pScore, 50);

  // Ensure default constants match canonical 15% Performance (4/3/3/2/3) & 20% Scalability (7/6/7) splits
  assert.deepEqual(DEFAULT_SCALABILITY_WEIGHTS, {
    scalingResponsivenessWeight: 0.35,
    resourceElasticityWeight: 0.30,
    scalingStabilityWeight: 0.35,
  });
  assert.deepEqual(DEFAULT_PERFORMANCE_WEIGHTS, {
    latencyDriftWeight: 0.2667,
    fanOutWeight: 0.2,
    throughputWeight: 0.2,
    resourceWeight: 0.1333,
    anomalyWeight: 0.2,
  });

  // 7. Rollup checks
  const fullRollup = rollupPerfScale('auth-svc', 100, 100);
  assert.equal(fullRollup.performancePts, 15);
  assert.equal(fullRollup.scalabilityPts, 20);
  assert.equal(fullRollup.totalPts, 35);
  assert.equal(fullRollup.totalPercentOfDimension, 100);

  const partialRollup = rollupPerfScale('orders-svc', 80, 60);
  assert.equal(partialRollup.performancePts, 12);
  assert.equal(partialRollup.scalabilityPts, 12);
  assert.equal(partialRollup.totalPts, 24);
  assert.equal(partialRollup.totalPercentOfDimension, 68.6);

  const invalidRollup = rollupPerfScale('broken-svc', Number.NaN, 150);
  assert.equal(invalidRollup.performancePts, 0);
  assert.equal(invalidRollup.scalabilityPts, 20);
  assert.equal(invalidRollup.totalPts, 20);

  // 8. Determinism check
  const det1 = sEngine.calculateSScore({
    serviceId: 'det-svc',
    scalingResponsivenessScore: 0.2,
    resourceElasticityScore: 0.3,
    scalingStabilityScore: 0.4,
  });
  const det2 = sEngine.calculateSScore({
    serviceId: 'det-svc',
    scalingResponsivenessScore: 0.2,
    resourceElasticityScore: 0.3,
    scalingStabilityScore: 0.4,
  });
  assert.equal(det1.sScore, det2.sScore);
  assert.deepEqual(det1.componentPenalties, det2.componentPenalties);
  assert.equal(det1.gateApplied, det2.gateApplied);

  console.log('[OK] All Scalability, PScore parity, and 35% Rollup unit tests passed!');
}

runScalabilityAndPScoreTests();
