import { useEffect, useRef } from "react";

function drawParabola(canvas) {
  const {width, height} = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const resolution = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * resolution);
  canvas.height = Math.round(height * resolution);
  const pen = canvas.getContext("2d");
  if (!pen) return;
  pen.scale(resolution, resolution);
  const cell = Math.max(23, Math.min(40, width / 11));
  const origin = {x: width * .35, y: height * .72};
  function line(x1, y1, x2, y2) {
    pen.beginPath();
    pen.moveTo(x1, y1);
    pen.lineTo(x2, y2);
    pen.stroke();
  }
  pen.strokeStyle = "#456c4528";
  for (let x = origin.x % cell; x < width; x += cell) line(x, 0, x, height);
  for (let y = origin.y % cell; y < height; y += cell) line(0, y, width, y);
  pen.strokeStyle = "#456c4570";
  line(0, origin.y, width, origin.y);
  line(origin.x, 0, origin.x, height);
  pen.fillStyle = "#4e6f52";
  pen.font = "italic 14px Georgia";
  pen.fillText("y", origin.x + 9, 20);
  pen.fillText("x", width - 21, origin.y - 8);

  const horizontalScale = width / 7.6;
  const verticalScale = height * .12;
  const yAt = (x) => origin.y - ((x - 2) ** 2 - 1) * verticalScale;
  pen.beginPath();
  for (let step = 0; step <= 150; step++) {
    const x = -1.5 + step * .048;
    const point = [origin.x + x * horizontalScale, yAt(x)];
    if (!step) pen.moveTo(...point);
    else pen.lineTo(...point);
  }
  pen.lineWidth = 3;
  pen.strokeStyle = "#3b7e53";
  pen.stroke();
  for (const x of [1, 2, 3]) {
    pen.beginPath();
    pen.arc(origin.x + x * horizontalScale, yAt(x), 4.5, 0, Math.PI * 2);
    pen.fillStyle = "#f4f9e3";
    pen.fill();
    pen.lineWidth = 2;
    pen.stroke();
  }
  pen.globalCompositeOperation = "destination-in";
  const fade = pen.createLinearGradient(0, 0, Math.max(width * .17, 35), 0);
  fade.addColorStop(0, "transparent");
  fade.addColorStop(1, "black");
  pen.fillStyle = fade;
  pen.fillRect(0, 0, width, height);
}

export default function Parabola() {
  const canvas = useRef(null);

  useEffect(() => {
    const target = canvas.current;
    const observer = new ResizeObserver(() => drawParabola(target));
    observer.observe(target);
    return () => observer.disconnect();
  }, []);

  return (
    <div className="hero-graph" aria-hidden="true">
      <canvas ref={canvas} />
      <span className="formula">y = x² − 4x + 3</span>
    </div>
  );
}
