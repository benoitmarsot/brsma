// Author: benoitmarsot

import { useRef } from "react";

type Props = {
  className: string;
  label: string;
  controls: string;
  orientation?: "vertical" | "horizontal";
  reverse?: boolean;
  min: number;
  max: number;
  value: number;
  onResize: (value: number) => void;
};

export function PaneDivider({ className, label, controls, orientation = "vertical", reverse = false,
  min, max, value, onResize }: Props) {
  const start = useRef({ position: 0, value: 0 });
  const vertical = orientation === "vertical";
  const direction = reverse ? -1 : 1;

  function resize(next: number) {
    onResize(Math.min(max, Math.max(min, Math.round(next))));
  }

  return (
    <div className={`pane-resize ${className}`} role="separator" aria-label={label} aria-controls={controls}
      aria-orientation={orientation} aria-valuemin={min} aria-valuemax={max}
      aria-valuenow={value} aria-valuetext={`${value}%`} tabIndex={0}
      onPointerDown={(event) => {
        if (event.button !== 0 || !event.isPrimary) return;
        event.currentTarget.focus();
        event.currentTarget.setPointerCapture(event.pointerId);
        start.current = { position: vertical ? event.clientX : event.clientY, value };
      }}
      onPointerMove={(event) => {
        const divider = event.currentTarget;
        if (!divider.hasPointerCapture(event.pointerId)) return;
        const available = vertical ? divider.parentElement?.clientWidth : divider.parentElement?.clientHeight;
        if (!available) return;
        const position = vertical ? event.clientX : event.clientY;
        resize(start.current.value + direction * (position - start.current.position) * 100 / available);
      }}
      onKeyDown={(event) => {
        switch (event.key) {
          case vertical ? "ArrowLeft" : "ArrowUp": resize(value - direction * 2); break;
          case vertical ? "ArrowRight" : "ArrowDown": resize(value + direction * 2); break;
          case "Home": resize(min); break;
          case "End": resize(max); break;
          default: return;
        }
        event.preventDefault();
      }}
    />
  );
}
