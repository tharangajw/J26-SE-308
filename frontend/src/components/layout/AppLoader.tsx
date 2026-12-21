import React, { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';

interface AppLoaderProps {
  minDurationMs?: number;
}

/**
 * Full-screen initial splash loader using the Meshora logo.
 * Displays until the document finishes loading (and at least `minDurationMs`)
 * before fading out smoothly. Skipped on standalone printable report routes.
 */
export const AppLoader: React.FC<AppLoaderProps> = ({ minDurationMs = 900 }) => {
  const isPrintableRoute =
    typeof window !== 'undefined' && window.location.pathname.startsWith('/reports/');
  const [visible, setVisible] = useState(!isPrintableRoute);

  useEffect(() => {
    if (isPrintableRoute) return;

    const startTime = Date.now();
    let timerId: number | undefined;

    const finishLoading = () => {
      const elapsed = Date.now() - startTime;
      const remaining = Math.max(0, minDurationMs - elapsed);
      timerId = window.setTimeout(() => {
        setVisible(false);
      }, remaining);
    };

    if (document.readyState === 'complete') {
      finishLoading();
    } else {
      window.addEventListener('load', finishLoading, { once: true });
    }

    return () => {
      window.removeEventListener('load', finishLoading);
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
      }
    };
  }, [isPrintableRoute, minDurationMs]);

  return (
    <AnimatePresence>
      {visible && (
        <motion.div
          key="app-loader"
          initial={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
          aria-label="Loading application"
          role="status"
          className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-background select-none"
        >
          {/* Subtle ambient glow matching the Meshora logo palette */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute h-64 w-96 rounded-full bg-gradient-to-r from-sky-500/15 via-blue-500/10 to-purple-600/15 blur-3xl"
          />

          <motion.div
            initial={{ opacity: 0, scale: 0.96 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.4, ease: 'easeOut' }}
            className="relative flex flex-col items-center gap-6"
          >
            <motion.img
              src="/logo.png"
              alt="Meshora"
              className="h-14 sm:h-16 w-auto object-contain drop-shadow-[0_0_24px_rgba(56,189,248,0.18)]"
              animate={{ opacity: [0.85, 1, 0.85] }}
              transition={{ duration: 2, repeat: Infinity, ease: 'easeInOut' }}
            />

            {/* Indeterminate sleek progress bar */}
            <div className="w-48 h-[2px] rounded-full bg-surface-secondary overflow-hidden border border-border/30">
              <motion.div
                className="h-full w-1/2 rounded-full bg-gradient-to-r from-sky-400 via-blue-500 to-purple-500"
                initial={{ x: '-100%' }}
                animate={{ x: '200%' }}
                transition={{
                  duration: 1.15,
                  repeat: Infinity,
                  ease: [0.4, 0, 0.2, 1],
                }}
              />
            </div>

            <span className="text-[11px] font-medium uppercase tracking-[0.22em] text-text-muted">
              Loading Workspace
            </span>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};
