import React from 'react';

interface HighlightWordProps {
  children: React.ReactNode;
  accent?: 'blue' | 'perf' | 'emerald' | 'amber';
  underline?: 'wave' | 'oval' | 'none';
  className?: string;
}

/**
 * Editorial serif highlighted keyword inspired by tharangajayawardhana.me,
 * adapted for dark theme with subtle hand-drawn SVG accents.
 */
export const EditorialHighlight: React.FC<HighlightWordProps> = ({
  children,
  accent = 'blue',
  underline = 'wave',
  className = '',
}) => {
  const colorClass =
    accent === 'perf'
      ? 'text-[#FB923C]'
      : accent === 'emerald'
      ? 'text-emerald-400'
      : accent === 'amber'
      ? 'text-[#F5C451]'
      : 'text-[#60A5FA]';

  const strokeColor =
    accent === 'perf'
      ? '#F5C451'
      : accent === 'emerald'
      ? '#34D399'
      : accent === 'amber'
      ? '#60A5FA'
      : '#60A5FA';

  const secondaryStroke =
    accent === 'perf'
      ? '#FB923C'
      : accent === 'blue'
      ? '#F5C451'
      : '#60A5FA';

  return (
    <span className={`relative inline-block font-serif-editorial font-semibold ${colorClass} ${className}`}>
      <span className="relative z-10">{children}</span>
      {underline === 'wave' && (
        <svg
          aria-hidden="true"
          viewBox="0 0 180 14"
          fill="none"
          preserveAspectRatio="none"
          className="pointer-events-none absolute -bottom-1.5 left-0 h-3 w-full opacity-80"
        >
          <path
            d="M3 9.5C42 3.5 92 2.5 177 8.5"
            stroke={strokeColor}
            strokeWidth="2.2"
            strokeLinecap="round"
          />
          <path
            d="M12 12.2C56 7.5 112 7.5 168 11.2"
            stroke={secondaryStroke}
            strokeWidth="1.2"
            strokeLinecap="round"
            strokeOpacity="0.55"
          />
        </svg>
      )}
      {underline === 'oval' && (
        <svg
          aria-hidden="true"
          viewBox="0 0 210 64"
          fill="none"
          preserveAspectRatio="none"
          className="pointer-events-none absolute -inset-x-3 -inset-y-1.5 h-[calc(100%+12px)] w-[calc(100%+24px)] opacity-75"
        >
          <ellipse
            cx="105"
            cy="32"
            rx="100"
            ry="26"
            stroke={strokeColor}
            strokeWidth="1.75"
            strokeOpacity="0.7"
          />
          <ellipse
            cx="106"
            cy="33"
            rx="96"
            ry="23"
            stroke={secondaryStroke}
            strokeWidth="1.1"
            strokeOpacity="0.4"
            transform="rotate(-1.5 106 33)"
          />
        </svg>
      )}
    </span>
  );
};

/** Subtle 4-point warm gold sparkle matching the capability cards in the reference */
export const EditorialSparkle: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg
    aria-hidden="true"
    viewBox="0 0 24 24"
    fill="none"
    className={`pointer-events-none text-[#F5C451]/70 ${className}`}
  >
    <path
      d="M12 2L14.2 9.8L22 12L14.2 14.2L12 22L9.8 14.2L2 12L9.8 9.8L12 2Z"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinejoin="round"
    />
  </svg>
);

/** Subtle connected-node micro-doodle for eyebrow headers */
export const EditorialNodesDoodle: React.FC<{ className?: string }> = ({ className = 'h-3.5 w-12' }) => (
  <svg aria-hidden="true" viewBox="0 0 64 16" fill="none" className={`shrink-0 ${className}`}>
    <line x1="12" y1="8" x2="26" y2="8" stroke="#60A5FA" strokeWidth="1.2" strokeDasharray="2 2" strokeOpacity="0.65" />
    <line x1="38" y1="8" x2="52" y2="8" stroke="#F5C451" strokeWidth="1.2" strokeDasharray="2 2" strokeOpacity="0.65" />
    <circle cx="8" cy="8" r="4" stroke="#60A5FA" strokeWidth="1.5" fill="rgba(96,165,250,0.12)" />
    <rect x="27" y="4" width="10" height="8" rx="2" stroke="#F5C451" strokeWidth="1.4" fill="rgba(245,196,81,0.12)" />
    <circle cx="56" cy="8" r="4" stroke="#34D399" strokeWidth="1.5" fill="rgba(52,211,153,0.15)" />
  </svg>
);

/** Faint dashed arc backdrop for rounded feature shells */
export const ShellBackdropArc: React.FC = () => (
  <svg
    aria-hidden="true"
    viewBox="0 0 900 320"
    fill="none"
    preserveAspectRatio="none"
    className="pointer-events-none absolute inset-0 h-full w-full opacity-[0.16]"
  >
    <path
      d="M-40 280C180 60 470 40 940 220"
      stroke="url(#perf-arc-grad)"
      strokeWidth="1.4"
      strokeDasharray="6 8"
    />
    <path
      d="M120 330C380 140 650 110 960 60"
      stroke="url(#perf-arc-grad-2)"
      strokeWidth="1"
      strokeDasharray="4 10"
    />
    <defs>
      <linearGradient id="perf-arc-grad" x1="0" y1="0" x2="900" y2="280" gradientUnits="userSpaceOnUse">
        <stop stopColor="#60A5FA" stopOpacity="0.1" />
        <stop offset="0.5" stopColor="#60A5FA" stopOpacity="0.7" />
        <stop offset="1" stopColor="#F5C451" stopOpacity="0.2" />
      </linearGradient>
      <linearGradient id="perf-arc-grad-2" x1="120" y1="330" x2="960" y2="60" gradientUnits="userSpaceOnUse">
        <stop stopColor="#FB923C" stopOpacity="0.1" />
        <stop offset="0.5" stopColor="#FB923C" stopOpacity="0.5" />
        <stop offset="1" stopColor="#60A5FA" stopOpacity="0.1" />
      </linearGradient>
    </defs>
  </svg>
);
