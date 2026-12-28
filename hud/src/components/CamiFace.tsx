import { useEffect, useRef } from "react";
import * as THREE from "three";
import {
  FACE_EDGES,
  FACE_VERTEX_COUNT,
  FACE_VERTICES,
  JAW_INDICES,
  LOWER_LIP_INDICES,
  UPPER_LIP_INDICES,
} from "../faceMeshData";
import type { CamiState, Counts } from "../types";
import { AnimatedNumber } from "./AnimatedNumber";

const UPPER_SET = new Set(UPPER_LIP_INDICES);
const LOWER_SET = new Set(LOWER_LIP_INDICES);
const JAW_SET = new Set(JAW_INDICES);

function makeGlowTexture(): THREE.CanvasTexture | null {
  const c = document.createElement("canvas");
  c.width = 64;
  c.height = 64;
  const ctx = c.getContext("2d");
  if (!ctx) return null;
  const g = ctx.createRadialGradient(32, 32, 2, 32, 32, 30);
  g.addColorStop(0, "rgba(255, 225, 230, 1)");
  g.addColorStop(0.28, "rgba(255, 42, 75, 0.92)");
  g.addColorStop(0.62, "rgba(180, 12, 40, 0.35)");
  g.addColorStop(1, "rgba(90, 0, 18, 0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 64, 64);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

/**
 * Gideon-style 3D holographic face for Cami.
 * Renders the MediaPipe canonical face mesh (Apache-2.0) locally via three.js
 * as glowing crimson particles + thin wireframe contour lines, with real-time
 * Web Audio lip sync, four visual states, and a compact live-counts ring.
 */
export function CamiFace({
  counts,
  pulsing,
  state,
  audioLevelRef,
  reduceMotion,
}: {
  counts: Counts;
  pulsing: boolean;
  state: CamiState;
  audioLevelRef: { current: number };
  reduceMotion: boolean;
}) {
  const mountRef = useRef<HTMLDivElement>(null);
  const stateRef = useRef<CamiState>(state);
  const reduceRef = useRef<boolean>(reduceMotion);
  stateRef.current = state;
  reduceRef.current = reduceMotion;

  useEffect(() => {
    const host = mountRef.current;
    if (!host) return;

    const width = Math.max(host.clientWidth || 300, 180);
    const height = Math.max(host.clientHeight || 300, 180);

    // Precompute lip/jaw deformation weights per vertex (zero allocations per frame)
    const lipWeight = new Float32Array(FACE_VERTEX_COUNT);
    for (let i = 0; i < FACE_VERTEX_COUNT; i++) {
      if (LOWER_SET.has(i)) lipWeight[i] = -1.0;
      else if (UPPER_SET.has(i)) lipWeight[i] = 0.24;
      else if (JAW_SET.has(i)) lipWeight[i] = -0.45;
    }

    // Skip canvas rendering in jsdom unit tests; use WebGL via three.js (with 2D fallback) in real browsers
    const isJsdom = typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);
    if (isJsdom) return;

    let renderer: THREE.WebGLRenderer | null = null;
    // Probe quietly first: three.js console.errors when WebGL is missing (no GPU, blocklisted driver) before it throws.
    const probe = document.createElement("canvas");
    const hasWebGL = !!(probe.getContext("webgl2") || probe.getContext("webgl"));
    if (hasWebGL) try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      renderer = null;
    }

    if (!renderer) {
      // Lightweight 2D Canvas fallback (e.g. jsdom unit tests)
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      canvas.className = "cami-canvas";
      host.innerHTML = "";
      host.appendChild(canvas);
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      let raf = 0;
      const draw2d = (now: number) => {
        const t = now * 0.001;
        const st = stateRef.current;
        const rm = reduceRef.current;
        const amp = st === "speaking" ? Math.max(0.08, audioLevelRef.current) : 0;
        ctx.clearRect(0, 0, width, height);
        const cx = width * 0.5;
        const cy = height * 0.52;
        const sc = Math.min(width, height) * 0.36;
        const yaw = rm ? 0 : Math.sin(t * 0.6) * 0.16;
        const cosY = Math.cos(yaw);
        const sinY = Math.sin(yaw);

        ctx.strokeStyle = `rgba(220, 20, 60, ${st === "speaking" ? 0.38 + amp * 0.25 : 0.22})`;
        ctx.lineWidth = 0.7;
        ctx.beginPath();
        for (let e = 0; e < FACE_EDGES.length; e += 2) {
          const a = FACE_EDGES[e] * 3;
          const b = FACE_EDGES[e + 1] * 3;
          const ax = FACE_VERTICES[a] * cosY + FACE_VERTICES[a + 2] * sinY;
          const ay = FACE_VERTICES[a + 1] + lipWeight[FACE_EDGES[e]] * amp * 0.11;
          const bx = FACE_VERTICES[b] * cosY + FACE_VERTICES[b + 2] * sinY;
          const by = FACE_VERTICES[b + 1] + lipWeight[FACE_EDGES[e + 1]] * amp * 0.11;
          ctx.moveTo(cx + ax * sc, cy - ay * sc);
          ctx.lineTo(cx + bx * sc, cy - by * sc);
        }
        ctx.stroke();

        ctx.fillStyle = st === "speaking" ? "#ff4d6d" : "#e11d48";
        for (let i = 0; i < FACE_VERTEX_COUNT; i++) {
          const k = i * 3;
          const px = FACE_VERTICES[k] * cosY + FACE_VERTICES[k + 2] * sinY;
          const py = FACE_VERTICES[k + 1] + lipWeight[i] * amp * 0.11;
          ctx.fillRect(cx + px * sc - 1, cy - py * sc - 1, 2, 2);
        }
        if (!rm) raf = requestAnimationFrame(draw2d);
      };
      raf = requestAnimationFrame(draw2d);
      return () => {
        cancelAnimationFrame(raf);
        host.innerHTML = "";
      };
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height);
    renderer.setClearColor(0x000000, 0);
    renderer.domElement.className = "cami-canvas";
    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, width / height, 0.1, 20);
    camera.position.set(0, 0.03, 3.05);

    const group = new THREE.Group();
    scene.add(group);

    // Base & working vertex buffers (reused in-place each frame -> 60fps, zero GC churn)
    const positions = new Float32Array(FACE_VERTICES);
    const pointGeom = new THREE.BufferGeometry();
    const posAttr = new THREE.BufferAttribute(positions, 3);
    posAttr.setUsage(THREE.DynamicDrawUsage);
    pointGeom.setAttribute("position", posAttr);

    // Per-vertex crimson gradient colors (brighter around eyes/lips/nose bridge, deeper crimson at edges)
    const colors = new Float32Array(FACE_VERTEX_COUNT * 3);
    for (let i = 0; i < FACE_VERTEX_COUNT; i++) {
      const z = FACE_VERTICES[i * 3 + 2];
      const depth = Math.max(0, Math.min(1, (z + 0.6) / 1.3));
      const isMouth = LOWER_SET.has(i) || UPPER_SET.has(i);
      colors[i * 3] = isMouth ? 1.0 : 0.72 + depth * 0.28;
      colors[i * 3 + 1] = isMouth ? 0.22 : 0.05 + depth * 0.14;
      colors[i * 3 + 2] = isMouth ? 0.30 : 0.10 + depth * 0.16;
    }
    pointGeom.setAttribute("color", new THREE.BufferAttribute(colors, 3));

    const glowTex = makeGlowTexture();
    const pointMat = new THREE.PointsMaterial({
      size: 0.058,
      map: glowTex ?? undefined,
      vertexColors: true,
      transparent: true,
      opacity: 0.92,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      sizeAttenuation: true,
    });
    const points = new THREE.Points(pointGeom, pointMat);
    group.add(points);

    // Thin holographic crimson wireframe/contour lines sharing the same dynamic position buffer
    const wireGeom = new THREE.BufferGeometry();
    wireGeom.setAttribute("position", posAttr);
    wireGeom.setIndex(new THREE.BufferAttribute(FACE_EDGES, 1));
    const wireMat = new THREE.LineBasicMaterial({
      color: 0xdc143c,
      transparent: true,
      opacity: 0.26,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const wire = new THREE.LineSegments(wireGeom, wireMat);
    group.add(wire);

    // Outer ambient holographic particle halo (swirls strongly during "thinking")
    const HALO_N = 96;
    const haloBase = new Float32Array(HALO_N * 3);
    const haloPos = new Float32Array(HALO_N * 3);
    for (let i = 0; i < HALO_N; i++) {
      const a = (i / HALO_N) * Math.PI * 2;
      const r = 1.08 + (i % 7) * 0.045;
      const y = ((i % 11) - 5) * 0.16;
      haloBase[i * 3] = Math.cos(a) * r;
      haloBase[i * 3 + 1] = y;
      haloBase[i * 3 + 2] = Math.sin(a) * r * 0.45 - 0.15;
    }
    haloPos.set(haloBase);
    const haloGeom = new THREE.BufferGeometry();
    const haloAttr = new THREE.BufferAttribute(haloPos, 3);
    haloAttr.setUsage(THREE.DynamicDrawUsage);
    haloGeom.setAttribute("position", haloAttr);
    const haloMat = new THREE.PointsMaterial({
      size: 0.042,
      map: glowTex ?? undefined,
      color: 0xff2a4b,
      transparent: true,
      opacity: 0.35,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const halo = new THREE.Points(haloGeom, haloMat);
    scene.add(halo);

    let swirlBlend = 0;
    let raf = 0;
    let alive = true;

    const ro = typeof ResizeObserver !== "undefined"
      ? new ResizeObserver(() => {
          if (!renderer || !host) return;
          const w = Math.max(host.clientWidth || 300, 180);
          const h = Math.max(host.clientHeight || 300, 180);
          camera.aspect = w / h;
          camera.updateProjectionMatrix();
          renderer.setSize(w, h);
        })
      : null;
    ro?.observe(host);

    const animate = (now: number) => {
      if (!alive || !renderer) return;
      const t = now * 0.001;
      const st = stateRef.current;
      const rm = reduceRef.current;
      const amp = st === "speaking" ? Math.max(0.05, Math.min(1, audioLevelRef.current)) : 0;

      // Smoothly blend thinking swirl
      const targetSwirl = !rm && st === "thinking" ? 1 : 0;
      swirlBlend += (targetSwirl - swirlBlend) * 0.08;

      // Update face vertices in-place: lip sync + subtle thinking swirl
      for (let i = 0; i < FACE_VERTEX_COUNT; i++) {
        const k = i * 3;
        let x = FACE_VERTICES[k];
        let y = FACE_VERTICES[k + 1];
        let z = FACE_VERTICES[k + 2];

        const lw = lipWeight[i];
        if (lw !== 0 && amp > 0.002) {
          y += lw * amp * 0.135;
          if (lw < 0) z += amp * 0.032; // slight forward jaw projection when speaking
        }

        if (swirlBlend > 0.005) {
          const r = Math.hypot(x, z);
          const ang = Math.atan2(z, x) + swirlBlend * (0.55 * Math.sin(t * 2.4 + y * 3.1));
          const drift = 1 + swirlBlend * 0.08 * Math.sin(t * 3.0 + i * 0.15);
          x = Math.cos(ang) * r * drift;
          z = Math.sin(ang) * r * drift;
        }

        positions[k] = x;
        positions[k + 1] = y;
        positions[k + 2] = z;
      }
      posAttr.needsUpdate = true;

      // Subtle floating + natural head motion (Gideon-style hologram)
      if (rm) {
        group.rotation.set(0, 0, 0);
        group.position.set(0, 0, 0);
        halo.rotation.set(0, 0, 0);
      } else {
        const speakNod = st === "speaking" ? amp * 0.05 : 0;
        group.rotation.y = Math.sin(t * 0.55) * 0.18 + Math.sin(t * 0.23) * 0.06;
        group.rotation.x = Math.sin(t * 0.42) * 0.06 - speakNod;
        group.rotation.z = Math.cos(t * 0.35) * 0.025;
        group.position.y = Math.sin(t * 1.15) * 0.032;

        // Halo particles orbit softly in idle, accelerate in thinking
        const speed = st === "thinking" ? 1.85 : st === "listening" ? 0.65 : 0.22;
        halo.rotation.y = t * speed;
        halo.rotation.z = Math.sin(t * 0.4) * 0.12;
      }

      // State-driven crimson glow intensity
      const breathe = rm ? 0.5 : 0.5 + 0.5 * Math.sin(t * 1.6);
      if (st === "speaking") {
        pointMat.size = 0.062 + amp * 0.032;
        pointMat.opacity = 0.92 + amp * 0.08;
        wireMat.opacity = 0.30 + amp * 0.26;
        haloMat.opacity = 0.45 + amp * 0.35;
      } else if (st === "thinking") {
        pointMat.size = 0.062 + breathe * 0.012;
        pointMat.opacity = 0.88;
        wireMat.opacity = 0.18 + breathe * 0.14;
        haloMat.opacity = 0.62;
      } else if (st === "listening") {
        pointMat.size = 0.064 + breathe * 0.010;
        pointMat.opacity = 0.94;
        wireMat.opacity = 0.34;
        haloMat.opacity = 0.55;
      } else {
        // idle: slow breathing crimson glow
        pointMat.size = 0.054 + breathe * 0.008;
        pointMat.opacity = 0.80 + breathe * 0.14;
        wireMat.opacity = 0.20 + breathe * 0.10;
        haloMat.opacity = 0.24 + breathe * 0.14;
      }

      renderer.render(scene, camera);
      raf = requestAnimationFrame(animate);
    };

    raf = requestAnimationFrame(animate);

    return () => {
      alive = false;
      cancelAnimationFrame(raf);
      ro?.disconnect();
      pointGeom.dispose();
      wireGeom.dispose();
      haloGeom.dispose();
      pointMat.dispose();
      wireMat.dispose();
      haloMat.dispose();
      glowTex?.dispose();
      renderer?.dispose();
      host.innerHTML = "";
    };
  }, [audioLevelRef]);

  const hot = counts.needs > 0;
  return (
    <div
      className={`reactor cami-stage state-${state}${hot ? " hot" : ""}${pulsing ? " pulse" : ""}`}
      data-testid="reactor"
      data-cami-state={state}
      role="img"
      aria-label={`Cami (${state}): ${counts.needs} need you, ${counts.ready} ready, ${counts.builds_running} builds running`}
    >
      {/* Crimson orbital rings & listening ripple waves */}
      <svg className="cami-rings" viewBox="0 0 240 240" aria-hidden="true">
        <defs>
          <radialGradient id="cami-core" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="#dc143c" stopOpacity="0.32" />
            <stop offset="58%" stopColor="#5c0617" stopOpacity="0.18" />
            <stop offset="100%" stopColor="#050203" stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle cx="120" cy="120" r="108" fill="url(#cami-core)" />
        <circle cx="120" cy="120" r="114" className="rr ring-outer spin slow" strokeDasharray="3 7" />
        <circle cx="120" cy="120" r="105" className="rr ring-crimson spin rev" strokeDasharray="70 26 14 26" />
        <circle cx="120" cy="120" r="96" className="rr ring-ember spin med" strokeDasharray="110 48" />
        <circle cx="120" cy="120" r="88" className="rr ring-thin" strokeDasharray="2 5" />
        {/* Outward ripple rings shown in listening state */}
        <circle cx="120" cy="120" r="92" className="ripple ripple-1" />
        <circle cx="120" cy="120" r="92" className="ripple ripple-2" />
        <circle cx="120" cy="120" r="92" className="ripple ripple-3" />
      </svg>

      {/* 3D Gideon-style crimson holographic face canvas */}
      <div className="cami-mount" ref={mountRef} data-testid="cami-face" />

      {/* Compact live counts ring around the face */}
      <div className="cami-ring-counts">
        <div className="count-pill count-needs" title="Needs you">
          <AnimatedNumber value={counts.needs} testId="count-needs" />
          <small>need you</small>
        </div>
        <div className="count-pill count-ready" title="Ready to approve">
          <AnimatedNumber value={counts.ready} testId="count-ready" />
          <small>ready</small>
        </div>
        <div className="count-pill count-builds" title="Builds running">
          <AnimatedNumber value={counts.builds_running} testId="count-builds" />
          <small>running</small>
        </div>
      </div>

      <div className="cami-caption">
        <span className="cami-name">CAMI</span>
        <span className="cami-state-tag" data-testid="cami-state">{state}</span>
      </div>
    </div>
  );
}
