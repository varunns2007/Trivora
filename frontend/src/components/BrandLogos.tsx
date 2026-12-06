import React from "react";

interface LogoProps {
  className?: string;
}

export function SentinelLoopLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M12 2.5L20 6.5V12.5C20 17.2 16.6 20.9 12 22C7.4 20.9 4 17.2 4 12.5V6.5L12 2.5Z"
        stroke="#00D9FF"
        strokeWidth="1.6"
        fill="#00D9FF"
        fillOpacity="0.1"
      />
      <path
        d="M8.5 12.2A3.7 3.7 0 0 1 15.2 10M15.5 11.8A3.7 3.7 0 0 1 8.8 14"
        stroke="#00E59B"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
      <circle cx="12" cy="12" r="1.4" fill="#F5F5F5" />
    </svg>
  );
}

export function DockerLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <rect x="4" y="10" width="3" height="2.6" rx="0.4" fill="#2496ED" />
      <rect x="7.8" y="10" width="3" height="2.6" rx="0.4" fill="#2496ED" />
      <rect x="11.6" y="10" width="3" height="2.6" rx="0.4" fill="#2496ED" />
      <rect x="7.8" y="6.6" width="3" height="2.6" rx="0.4" fill="#2496ED" />
      <rect x="11.6" y="6.6" width="3" height="2.6" rx="0.4" fill="#2496ED" />
      <path
        d="M2.5 13.6H17.2C18.2 13.6 19.6 13.1 20.3 12C20.9 11.1 21 9.8 20.7 9C21.8 9.6 22.3 11 21.8 12.8C21 15.8 17.7 19.5 11.8 19.5C5.6 19.5 2.4 16.7 2.5 13.6Z"
        fill="#2496ED"
      />
    </svg>
  );
}

export function RenderLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M12 3C7.03 3 3 7.03 3 12V20.5H10.5V14.2C10.5 12.43 11.93 11 13.7 11H16.5C18.99 11 21 8.99 21 6.5C21 4.57 19.43 3 17.5 3H12Z"
        fill="#4285FF"
      />
      <circle cx="15.8" cy="15.8" r="3.2" fill="#00D9FF" />
    </svg>
  );
}

export function GeminiLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <defs>
        <linearGradient id="sl-gemini-grad" x1="3" y1="3" x2="21" y2="21" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#4285FF" />
          <stop offset="55%" stopColor="#A78BFA" />
          <stop offset="100%" stopColor="#00D9FF" />
        </linearGradient>
      </defs>
      <path
        d="M12 2.5C12.8 7.8 16.2 11.2 21.5 12C16.2 12.8 12.8 16.2 12 21.5C11.2 16.2 7.8 12.8 2.5 12C7.8 11.2 11.2 7.8 12 2.5Z"
        fill="url(#sl-gemini-grad)"
      />
    </svg>
  );
}

export function AdaptionLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <circle cx="12" cy="5.5" r="2.2" fill="#E879F9" />
      <circle cx="6" cy="17.5" r="2.2" fill="#A78BFA" />
      <circle cx="18" cy="17.5" r="2.2" fill="#00D9FF" />
      <path
        d="M12 7.7L6.9 15.6M12 7.7L17.1 15.6M8.2 17.5H15.8"
        stroke="#E879F9"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
      <circle cx="12" cy="13.5" r="1.6" fill="#F5F5F5" />
    </svg>
  );
}

export function ScikitLearnLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <circle cx="10" cy="13" r="6.5" stroke="#F89939" strokeWidth="1.8" fill="#F89939" fillOpacity="0.12" />
      <circle cx="16.5" cy="8.5" r="4.5" stroke="#3499CD" strokeWidth="1.8" fill="#3499CD" fillOpacity="0.14" />
    </svg>
  );
}

export function PythonLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <path
        d="M11.9 3C8.5 3 8.8 4.5 8.8 4.5V6.6H12.1V7.3H7.4C7.4 7.3 5 7 5 10.4C5 13.8 7.1 13.6 7.1 13.6H8.4V11.8C8.4 11.8 8.3 9.7 10.5 9.7H14.1C14.1 9.7 16.1 9.7 16.1 7.7V4.9C16.1 4.9 16.4 3 11.9 3Z"
        fill="#3776AB"
      />
      <path
        d="M12.1 21C15.5 21 15.2 19.5 15.2 19.5V17.4H11.9V16.7H16.6C16.6 16.7 19 17 19 13.6C19 10.2 16.9 10.4 16.9 10.4H15.6V12.2C15.6 12.2 15.7 14.3 13.5 14.3H9.9C9.9 14.3 7.9 14.3 7.9 16.3V19.1C7.9 19.1 7.6 21 12.1 21Z"
        fill="#FFD43B"
      />
    </svg>
  );
}

export function ReactLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="2" fill="#61DAFB" />
      <ellipse cx="12" cy="12" rx="9" ry="3.5" stroke="#61DAFB" strokeWidth="1.4" />
      <ellipse cx="12" cy="12" rx="9" ry="3.5" stroke="#61DAFB" strokeWidth="1.4" transform="rotate(60 12 12)" />
      <ellipse cx="12" cy="12" rx="9" ry="3.5" stroke="#61DAFB" strokeWidth="1.4" transform="rotate(120 12 12)" />
    </svg>
  );
}

export function FastAPILogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="#009688" fillOpacity="0.18" stroke="#00E59B" strokeWidth="1.5" />
      <path d="M12.7 6.5L8.2 13H11.8L11.2 17.5L15.8 11H12.2L12.7 6.5Z" fill="#00E59B" />
    </svg>
  );
}

export function SqliteLogo({ className = "w-5 h-5" }: LogoProps) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
      <ellipse cx="12" cy="6.5" rx="7" ry="2.6" stroke="#00D9FF" strokeWidth="1.5" fill="#00D9FF" fillOpacity="0.12" />
      <path d="M5 6.5V17.5C5 18.9 8.1 20 12 20C15.9 20 19 18.9 19 17.5V6.5" stroke="#00D9FF" strokeWidth="1.5" />
      <path d="M5 12C5 13.4 8.1 14.5 12 14.5C15.9 14.5 19 13.4 19 12" stroke="#4285FF" strokeWidth="1.3" />
    </svg>
  );
}
