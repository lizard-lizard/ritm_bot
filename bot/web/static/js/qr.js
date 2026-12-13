// Client-side SVG/Canvas QR renderer, printable studio card generator, and Telegram share helpers

import { copyText } from "./api.js";
import { cleanNicheLabel } from "./ui.js";

function inFinder(r, c, n) {
  return (r < 7 && c < 7) || (r < 7 && c >= n - 7) || (r >= n - 7 && c < 7);
}

function finderEyeSvg(x, y, fg, bg, rounded) {
  const outerR = rounded ? "1.5" : "0";
  const midR = rounded ? "0.95" : "0";
  const coreR = rounded ? "0.6" : "0";
  return (
    `<rect x="${x}" y="${y}" width="7" height="7" rx="${outerR}" fill="${fg}"/>` +
    `<rect x="${x + 1}" y="${y + 1}" width="5" height="5" rx="${midR}" fill="${bg}"/>` +
    `<rect x="${x + 2}" y="${y + 2}" width="3" height="3" rx="${coreR}" fill="${fg}"/>`
  );
}

export function renderQrMatrixSvg(
  matrix,
  {
    size = 208,
    style = "rounded",
    includeBrand = true,
    fg = "#111113",
    bg = "#FFFFFF",
    className = "qr-svg-graphic",
  } = {}
) {
  if (!Array.isArray(matrix) || !matrix.length) {
    return `<div class="qr-placeholder" style="width:${size}px;height:${size}px;"></div>`;
  }

  const normStyle = style === "classic" || style === "dots" ? style : "rounded";
  const n = matrix.length;
  const border = 2;
  const total = n + border * 2;
  const box = includeBrand && n >= 25 ? (n <= 29 ? 5 : n <= 41 ? 7 : 9) : 0;
  const c0 = box ? Math.floor((n - box) / 2) : -1;
  const c1 = box ? c0 + box - 1 : -1;

  const chunks = [
    `<svg class="${className}" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" width="${size}" height="${size}" shape-rendering="geometricPrecision" role="img" aria-label="QR-код для онлайн-записи">`,
    `<rect width="${total}" height="${total}" fill="${bg}"/>`,
    finderEyeSvg(border, border, fg, bg, normStyle !== "classic"),
    finderEyeSvg(border + n - 7, border, fg, bg, normStyle !== "classic"),
    finderEyeSvg(border, border + n - 7, fg, bg, normStyle !== "classic"),
  ];

  for (let r = 0; r < n; r++) {
    const row = matrix[r];
    const y = border + r;
    for (let c = 0; c < row.length; c++) {
      if (row[c] !== "1") continue;
      if (inFinder(r, c, n)) continue;
      if (box && r >= c0 && r <= c1 && c >= c0 && c <= c1) continue;
      const x = border + c;
      if (normStyle === "dots") {
        chunks.push(`<circle cx="${x + 0.5}" cy="${y + 0.5}" r="0.43" fill="${fg}"/>`);
      } else if (normStyle === "rounded") {
        chunks.push(
          `<rect x="${(x + 0.04).toFixed(2)}" y="${(y + 0.04).toFixed(2)}" width="0.92" height="0.92" rx="0.32" fill="${fg}"/>`
        );
      } else {
        chunks.push(`<rect x="${x}" y="${y}" width="1" height="1" fill="${fg}"/>`);
      }
    }
  }

  if (box) {
    const bx = border + c0;
    const by = border + c0;
    const pad = 0.25;
    const tx = bx + pad;
    const ty = by + pad;
    const tw = box - pad * 2;
    const s = tw / 24;
    const pulseD =
      `M ${(tx + 4.2 * s).toFixed(2)} ${(ty + 13 * s).toFixed(2)} ` +
      `h ${(3.1 * s).toFixed(2)} ` +
      `l ${(2.1 * s).toFixed(2)} ${(-5.2 * s).toFixed(2)} ` +
      `l ${(3.0 * s).toFixed(2)} ${(8.4 * s).toFixed(2)} ` +
      `l ${(2.3 * s).toFixed(2)} ${(-5.4 * s).toFixed(2)} ` +
      `l ${(1.7 * s).toFixed(2)} ${(2.2 * s).toFixed(2)} ` +
      `h ${(3.4 * s).toFixed(2)}`;

    chunks.push(
      `<rect x="${bx}" y="${by}" width="${box}" height="${box}" rx="${(box * 0.24).toFixed(2)}" fill="${bg}"/>`,
      `<rect x="${tx.toFixed(2)}" y="${ty.toFixed(2)}" width="${tw.toFixed(2)}" height="${tw.toFixed(2)}" rx="${(tw * 0.26).toFixed(2)}" fill="${bg}" stroke="${fg}" stroke-opacity="0.18" stroke-width="${Math.max(0.18, box * 0.04).toFixed(2)}"/>`,
      `<path d="${pulseD}" fill="none" stroke="${fg}" stroke-width="${Math.max(0.45, box * 0.1).toFixed(2)}" stroke-linecap="round" stroke-linejoin="round"/>`
    );
  }

  chunks.push("</svg>");
  return chunks.join("");
}

function drawRoundedRect(ctx, x, y, w, h, r) {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  if (typeof ctx.roundRect === "function") {
    ctx.roundRect(x, y, w, h, rad);
    return;
  }
  ctx.moveTo(x + rad, y);
  ctx.lineTo(x + w - rad, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
  ctx.lineTo(x + w, y + h - rad);
  ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
  ctx.lineTo(x + rad, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
  ctx.lineTo(x, y + rad);
  ctx.quadraticCurveTo(x, y, x + rad, y);
  ctx.closePath();
}

function fitText(ctx, text, maxWidth) {
  let out = String(text || "");
  if (ctx.measureText(out).width <= maxWidth) return out;
  while (out.length > 4 && ctx.measureText(`${out}…`).width > maxWidth) {
    out = out.slice(0, -1);
  }
  return `${out}…`;
}

export async function renderQrCardCanvasPng({
  matrix,
  style = "rounded",
  includeBrand = true,
  masterName = "",
  businessTitle = "",
  nicheLabel = "",
  serviceName = "",
  servicePrice = null,
  urlLabel = "",
  showBranding = true,
}) {
  const W = 1080;
  const H = 1350;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  const fontStack = '-apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", Roboto, sans-serif';
  const fg = "#111113";
  const muted = "#6e6e73";
  const borderCol = "#e5e5ea";

  // Crisp studio white canvas
  ctx.fillStyle = "#f5f5f7";
  ctx.fillRect(0, 0, W, H);

  // Outer card panel
  const cardX = 56;
  const cardY = 56;
  const cardW = W - 112;
  const cardH = H - 112;
  ctx.fillStyle = "#ffffff";
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 42);
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = borderCol;
  ctx.stroke();

  // Top mark & niche label
  const markX = W / 2 - 72;
  const markY = 104;
  ctx.strokeStyle = "rgba(17,17,19,0.22)";
  ctx.lineWidth = 3;
  drawRoundedRect(ctx, markX, markY, 44, 44, 12);
  ctx.stroke();

  ctx.beginPath();
  ctx.strokeStyle = fg;
  ctx.lineWidth = 3.5;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  const ms = 44 / 24;
  ctx.moveTo(markX + 4.2 * ms, markY + 13 * ms);
  ctx.lineTo(markX + 7.3 * ms, markY + 13 * ms);
  ctx.lineTo(markX + 9.4 * ms, markY + 7.8 * ms);
  ctx.lineTo(markX + 12.4 * ms, markY + 16.2 * ms);
  ctx.lineTo(markX + 14.7 * ms, markY + 10.8 * ms);
  ctx.lineTo(markX + 16.4 * ms, markY + 13 * ms);
  ctx.lineTo(markX + 19.8 * ms, markY + 13 * ms);
  ctx.stroke();

  ctx.fillStyle = fg;
  ctx.font = `700 32px ${fontStack}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText("РИТМ", markX + 58, markY + 23);

  // Master title & specialization
  ctx.textAlign = "center";
  ctx.fillStyle = fg;
  ctx.font = `700 50px ${fontStack}`;
  ctx.fillText(fitText(ctx, masterName || "Специалист", cardW - 120), W / 2, 224);

  const subText = businessTitle || cleanNicheLabel(nicheLabel) || "Онлайн-запись";
  ctx.fillStyle = muted;
  ctx.font = `500 28px ${fontStack}`;
  ctx.fillText(fitText(ctx, subText, cardW - 140), W / 2, 276);

  // Optional highlighted service pill
  let qrBoxTop = 342;
  if (serviceName) {
    const label = servicePrice !== null && servicePrice !== undefined
      ? `${serviceName} · ${Number(servicePrice).toLocaleString("ru-RU")} ₽`
      : serviceName;
    ctx.font = `600 24px ${fontStack}`;
    const pillText = fitText(ctx, label, cardW - 180);
    const pillW = Math.min(cardW - 140, ctx.measureText(pillText).width + 52);
    const pillH = 50;
    const pillX = (W - pillW) / 2;
    const pillY = 314;
    ctx.fillStyle = "#f2f2f7";
    drawRoundedRect(ctx, pillX, pillY, pillW, pillH, 25);
    ctx.fill();
    ctx.fillStyle = fg;
    ctx.fillText(pillText, W / 2, pillY + pillH / 2 + 1);
    qrBoxTop = 392;
  }

  // QR Container Frame
  const qrFrameSize = 680;
  const qrFrameX = (W - qrFrameSize) / 2;
  const qrFrameY = qrBoxTop;
  ctx.fillStyle = "#ffffff";
  drawRoundedRect(ctx, qrFrameX, qrFrameY, qrFrameSize, qrFrameSize, 32);
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = borderCol;
  ctx.stroke();

  // Render QR Modules
  if (Array.isArray(matrix) && matrix.length) {
    const n = matrix.length;
    const border = 2;
    const total = n + border * 2;
    const innerPad = 36;
    const qrArea = qrFrameSize - innerPad * 2;
    const modSize = qrArea / total;
    const ox = qrFrameX + innerPad;
    const oy = qrFrameY + innerPad;
    const normStyle = style === "classic" || style === "dots" ? style : "rounded";
    const box = includeBrand && n >= 25 ? (n <= 29 ? 5 : n <= 41 ? 7 : 9) : 0;
    const c0 = box ? Math.floor((n - box) / 2) : -1;
    const c1 = box ? c0 + box - 1 : -1;

    const drawFinder = (r0, cStart) => {
      const fx = ox + (border + cStart) * modSize;
      const fy = oy + (border + r0) * modSize;
      const rad = normStyle !== "classic";
      ctx.fillStyle = fg;
      drawRoundedRect(ctx, fx, fy, 7 * modSize, 7 * modSize, rad ? 1.5 * modSize : 0);
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      drawRoundedRect(ctx, fx + modSize, fy + modSize, 5 * modSize, 5 * modSize, rad ? 0.95 * modSize : 0);
      ctx.fill();
      ctx.fillStyle = fg;
      drawRoundedRect(ctx, fx + 2 * modSize, fy + 2 * modSize, 3 * modSize, 3 * modSize, rad ? 0.6 * modSize : 0);
      ctx.fill();
    };

    drawFinder(0, 0);
    drawFinder(0, n - 7);
    drawFinder(n - 7, 0);

    ctx.fillStyle = fg;
    for (let r = 0; r < n; r++) {
      const row = matrix[r];
      for (let c = 0; c < row.length; c++) {
        if (row[c] !== "1") continue;
        if (inFinder(r, c, n)) continue;
        if (box && r >= c0 && r <= c1 && c >= c0 && c <= c1) continue;
        const x = ox + (border + c) * modSize;
        const y = oy + (border + r) * modSize;
        if (normStyle === "dots") {
          ctx.beginPath();
          ctx.arc(x + modSize * 0.5, y + modSize * 0.5, modSize * 0.43, 0, Math.PI * 2);
          ctx.fill();
        } else if (normStyle === "rounded") {
          drawRoundedRect(ctx, x + modSize * 0.04, y + modSize * 0.04, modSize * 0.92, modSize * 0.92, modSize * 0.32);
          ctx.fill();
        } else {
          ctx.fillRect(x, y, modSize + 0.3, modSize + 0.3);
        }
      }
    }

    if (box) {
      const bx = ox + (border + c0) * modSize;
      const by = oy + (border + c0) * modSize;
      const bw = box * modSize;
      ctx.fillStyle = "#ffffff";
      drawRoundedRect(ctx, bx, by, bw, bw, bw * 0.24);
      ctx.fill();

      const pad = 0.25 * modSize;
      const tx = bx + pad;
      const ty = by + pad;
      const tw = bw - pad * 2;
      ctx.fillStyle = "#ffffff";
      drawRoundedRect(ctx, tx, ty, tw, tw, tw * 0.26);
      ctx.fill();
      ctx.strokeStyle = "rgba(17,17,19,0.18)";
      ctx.lineWidth = Math.max(2, box * modSize * 0.04);
      ctx.stroke();

      const ps = tw / 24;
      ctx.beginPath();
      ctx.strokeStyle = fg;
      ctx.lineWidth = Math.max(4, box * modSize * 0.1);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.moveTo(tx + 4.2 * ps, ty + 13 * ps);
      ctx.lineTo(tx + 7.3 * ps, ty + 13 * ps);
      ctx.lineTo(tx + 9.4 * ps, ty + 7.8 * ps);
      ctx.lineTo(tx + 12.4 * ps, ty + 16.2 * ps);
      ctx.lineTo(tx + 14.7 * ps, ty + 10.8 * ps);
      ctx.lineTo(tx + 16.4 * ps, ty + 13 * ps);
      ctx.lineTo(tx + 19.8 * ps, ty + 13 * ps);
      ctx.stroke();
    }
  }

  // URL + Scan instructions footer
  const afterQrY = qrFrameY + qrFrameSize + 54;
  ctx.fillStyle = fg;
  ctx.font = `600 25px ${fontStack}`;
  ctx.fillText(fitText(ctx, urlLabel, cardW - 140), W / 2, afterQrY);

  ctx.fillStyle = muted;
  ctx.font = `500 24px ${fontStack}`;
  ctx.fillText("Наведите камеру телефона для онлайн-записи", W / 2, afterQrY + 46);

  if (showBranding) {
    ctx.fillStyle = "#8e8e93";
    ctx.font = `500 20px ${fontStack}`;
    ctx.fillText("Работает на Ритм", W / 2, cardY + cardH - 42);
  }

  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  const dataUrl = canvas.toDataURL("image/png");
  const base64 = dataUrl.includes(",") ? dataUrl.split(",")[1] : "";
  return { blob, dataUrl, base64 };
}

export function buildShareTemplatesClient(master, { url, service = null }) {
  if (service) {
    return [
      {
        id: "bio",
        title: "Шапка профиля (Instagram / Telegram / VK)",
        hint: "Короткий призыв + прямая ссылка на услугу",
        text: `Запись на «${service.name}» (${service.price} ₽) онлайн за 30 сек 👇\n${url}`,
      },
      {
        id: "reply",
        title: "Ответ клиенту в переписке",
        hint: "Отправьте прямо в личные сообщения",
        text: `Буду рад(а) видеть вас! Выбрать удобное окошко на «${service.name}» (${service.duration_min} мин · ${service.price} ₽) можно прямо в Telegram: ${url}`,
      },
      {
        id: "post",
        title: "Пост или сторис",
        hint: "Анонс услуги для ленты и канала",
        text: `✨ ${service.name} — ${service.price} ₽\n${master.display_name} · ${master.business_title}\n\nСвободные даты и время уже открыты для онлайн-записи без звонков:\n👉 ${url}`,
      },
    ];
  }
  return [
    {
      id: "bio",
      title: "Шапка профиля (Instagram / Telegram / VK)",
      hint: "Короткий призыв + основная ссылка",
      text: `Онлайн-запись на удобное время в Telegram 👇\n${url}`,
    },
    {
      id: "reply",
      title: "Ответ клиенту в переписке",
      hint: "Отправьте прямо в личные сообщения",
      text: `Чтобы выбрать услугу и удобное окошко, перейдите по моей ссылке для записи в Telegram — это займёт меньше минуты: ${url}`,
    },
    {
      id: "post",
      title: "Пост или сторис",
      hint: "Описание записи для ленты и канала",
      text: `📅 Открыта онлайн-запись (${master.business_title})\nВыбирайте услугу, дату и точное время 24/7 прямо в Telegram — без переписок и ожидания:\n👉 ${url}`,
    },
  ];
}

export function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function downloadSvgText(svgMarkup, filename) {
  const blob = new Blob([svgMarkup], { type: "image/svg+xml;charset=utf-8" });
  downloadBlob(blob, filename);
}

export async function openTelegramShare(url, text, onCopiedFallback) {
  const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text || "")}`;
  const tg = window.Telegram?.WebApp;
  if (tg?.openTelegramLink) {
    tg.openTelegramLink(shareUrl);
    return;
  }
  if (navigator.share) {
    try {
      await navigator.share({ title: "Онлайн-запись в Ритм", text: text || "", url });
      return;
    } catch (err) {
      if (err?.name === "AbortError") return;
    }
  }
  await copyText(url);
  onCopiedFallback?.();
}
