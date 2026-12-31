#!/usr/bin/env python3
"""
Plano B sem API: controla a janela do VSPhone no próprio PC.

Use quando o celular na nuvem foi cedido por outra conta e você não tem
AK/SK nem o dispositivo na sua conta. O Python clica nas posições fixas dos
botões dentro da janela do VSPhone e tira screenshot local só para detectar
mudança de cena — sem mandar print para IA nenhuma.

Instalar:  pip install pyautogui pygetwindow pillow
Testar:    python local_window.py sword            (dry-run, não clica)
           python local_window.py sword --execute  (clica de verdade)
Loop:      python local_window.py loop --execute --confirm-supervised --minutes 10

Deixe a janela do VSPhone visível, sem nada por cima, e não mexa no mouse
durante o loop. Ctrl+C para.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

# Frações da janela do VSPhone (1366x728 no teste de 27/12/2026).
BUTTONS = {
    "sword": (0.776, 0.706),
    "hand": (0.627, 0.858),
    "teleport": (0.758, 0.586),
    "warp_ok": (0.563, 0.756),
}
WINDOW_TITLE_HINT = "XVIP"  # ajuste se o título da sua janela for outro

# Pontos no chão ao redor do boneco (centro da tela), um por direção.
# Clicar no chão faz o boneco andar até lá. O loop gira pelas direções
# quando não acha monstro, em vez de ficar parado num canto só.
MOVE_POINTS = [
    ("norte", 0.500, 0.340),
    ("nordeste", 0.640, 0.400),
    ("leste", 0.680, 0.520),
    ("sudeste", 0.640, 0.640),
    ("sul", 0.500, 0.700),
    ("sudoeste", 0.360, 0.640),
    ("oeste", 0.320, 0.520),
    ("noroeste", 0.360, 0.400),
]


def find_window():
    import pygetwindow as gw

    matches = [w for w in gw.getAllWindows()
               if WINDOW_TITLE_HINT.lower() in (w.title or "").lower()]
    if not matches:
        titles = [w.title for w in gw.getAllWindows() if w.title]
        raise SystemExit(
            f"Janela com '{WINDOW_TITLE_HINT}' não encontrada. "
            f"Janelas abertas: {titles}\n"
            "Ajuste WINDOW_TITLE_HINT no topo deste arquivo.")
    win = matches[0]
    if win.isMinimized:
        win.restore()
    win.activate()
    time.sleep(0.5)
    return win


def tap(win, name: str, execute: bool) -> None:
    fx, fy = BUTTONS[name]
    x = int(win.left + fx * win.width)
    y = int(win.top + fy * win.height)
    print(f"{'[dry-run] ' if not execute else ''}Clique {name} em ({x}, {y}) "
          f"[janela {win.width}x{win.height} em {win.left},{win.top}]")
    if execute:
        import pyautogui
        pyautogui.click(x, y)


# --- Visão: reconhecimento de objetos por template (OpenCV) ---
# Coloque recortes PNG na pasta templates/ com estes nomes:
#   strawberry.png  nome/ícone do morango no chão (prioridade máxima)
#   card.png        carta no chão (Spore/Boa)
#   loot.png        qualquer item no chão
#   spore.png, poison_spore.png, boa.png, poporing.png   monstros
# Sem templates ou sem OpenCV, o loop volta ao modo simples (mudança de cena).
TEMPLATES_DIR = Path(__file__).with_name("templates")
PRIORITY_LOOT = ["strawberry", "card"]
MONSTERS = ["spore", "poison_spore", "boa", "poporing"]
MATCH_THRESHOLD = 0.80


def load_templates() -> dict:
    try:
        import cv2  # noqa: F401
    except ImportError:
        print("OpenCV não instalado: modo simples. Para visão: pip install opencv-python")
        return {}
    import cv2

    templates = {}
    for png in sorted(TEMPLATES_DIR.glob("*.png")):
        img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            templates[png.stem] = img
    if templates:
        print(f"Templates carregados: {', '.join(templates)}")
    else:
        print("Nenhum template em templates/: modo simples. "
              "Use o comando capture e recorte os objetos.")
    return templates


def grab_gray(win):
    import cv2
    import numpy as np
    import pyautogui

    region = (int(win.left + 0.15 * win.width), int(win.top + 0.10 * win.height),
              int(0.70 * win.width), int(0.75 * win.height))
    shot = pyautogui.screenshot(region=region)
    return cv2.cvtColor(np.array(shot), cv2.COLOR_RGB2GRAY)


def grab_color(win):
    import numpy as np
    import pyautogui

    region = (int(win.left + 0.15 * win.width), int(win.top + 0.10 * win.height),
              int(0.70 * win.width), int(0.75 * win.height))
    return np.array(pyautogui.screenshot(region=region))  # RGB


def detect_strawberry_color(rgb) -> float:
    """Reconhece o morango pela cor vermelha + formato, sem depender do fundo.

    O fundo do mapa muda (verde, amarelado), mas o morango é sempre um
    aglomerado vermelho compacto, mais alto que largo ou quase, com cabinho
    verde em cima. Retorna confiança 0..1 (0 = não achou).
    """
    import cv2
    import numpy as np

    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    red1 = cv2.inRange(hsv, np.array([0, 90, 60]), np.array([10, 255, 255]))
    red2 = cv2.inRange(hsv, np.array([168, 90, 60]), np.array([180, 255, 255]))
    mask = cv2.morphologyEx(red1 | red2, cv2.MORPH_CLOSE,
                            np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    best = 0.0
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if not 60 <= area <= 1500:
            continue
        x, y, w, h = cv2.boundingRect(cnt)
        # Morango é estreito; o chapéu do Spore (cogumelo vermelho) é largo.
        if w == 0 or h == 0 or not 0.45 <= w / h <= 1.15 or w > 48:
            continue
        solidity = area / (w * h)
        if solidity < 0.45:  # morango é compacto, não é fio/barra
            continue
        # Cabinho verde logo acima do vermelho aumenta a confiança.
        top = hsv[max(0, y - 10):y + 2, x:x + w]
        green = cv2.inRange(top, np.array([30, 60, 40]),
                            np.array([95, 255, 255]))
        confidence = 0.75 if green.any() else 0.6
        best = max(best, confidence)
    return best


def detect(win, templates: dict) -> dict:
    """Retorna {nome: melhor_score} dos objetos reconhecidos na tela."""
    try:
        import cv2
    except ImportError:
        return {}

    found = {}
    # Morango por cor/formato funciona mesmo sem template e com fundo variando.
    try:
        score = detect_strawberry_color(grab_color(win))
        if score:
            found["strawberry"] = score
    except Exception:
        pass
    if not templates:
        return found
    screen = grab_gray(win)
    for name, tpl in templates.items():
        if name == "strawberry_inventory":
            continue  # ícone de inventário não é o item no chão
        if tpl.shape[0] > screen.shape[0] or tpl.shape[1] > screen.shape[1]:
            continue
        result = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
        score = float(result.max())
        if score >= MATCH_THRESHOLD:
            found[name] = max(found.get(name, 0), round(score, 2))
    # O chapéu vermelho do Spore confunde a detecção por cor do morango.
    # Se um monstro foi reconhecido por template, ele manda: ataca primeiro.
    if any(m in found for m in MONSTERS) and found.get("strawberry", 0) <= 0.75:
        found.pop("strawberry", None)
    return found


def capture(win) -> None:
    import pyautogui

    out = Path(__file__).with_name("captura.png")
    pyautogui.screenshot(region=(win.left, win.top, win.width, win.height)).save(out)
    print(f"Salvo {out}. Recorte os objetos (morango, carta, loot, monstros) "
          "e salve em templates/ como strawberry.png, card.png, loot.png, "
          "spore.png, poison_spore.png, boa.png, poporing.png")


def center_fingerprint(win) -> str:
    import pyautogui

    region = (int(win.left + 0.30 * win.width), int(win.top + 0.20 * win.height),
              int(0.40 * win.width), int(0.50 * win.height))
    shot = pyautogui.screenshot(region=region).resize((64, 64)).convert("L")
    return hashlib.md5(shot.tobytes()).hexdigest()


def move(win, direction_index: int, execute: bool) -> None:
    name, fx, fy = MOVE_POINTS[direction_index % len(MOVE_POINTS)]
    x = int(win.left + fx * win.width)
    y = int(win.top + fy * win.height)
    print(f"{'[dry-run] ' if not execute else ''}Andando para {name}: clique no chão em ({x}, {y})")
    if execute:
        import pyautogui
        pyautogui.click(x, y)
    time.sleep(3)  # tempo de andar até o ponto


def teleport(win, execute: bool) -> None:
    tap(win, "teleport", execute)
    time.sleep(1.5)
    tap(win, "warp_ok", execute)
    time.sleep(3)


def run_loop(win, execute: bool, minutes: float, idle_seconds: float,
             move_after: float, vision: bool = False,
             patrol_seconds: float = 45.0) -> None:
    deadline = time.time() + minutes * 60
    last_change = time.time()
    last_fp = ""
    direction = 0
    moves_without_combat = 0
    unchanged_cycles = 0
    hand_cooldown = 0  # ciclos sem apertar a mãozinha (loot de outro jogador)
    last_patrol = time.time()
    # Visão desligada por padrão: a versão simples funcionou melhor.
    templates = load_templates() if (execute and vision) else {}
    print(f"Loop supervisionado por até {minutes:g} min. Ctrl+C para parar.")
    try:
        while time.time() < deadline:
            seen = detect(win, templates) if (execute and vision) else {}
            if seen:
                print(f"Reconhecido na tela: {seen}")
            # Prioridade: morango/carta no chão > loot comum > monstro.
            priority = [n for n in PRIORITY_LOOT if n in seen]
            if priority:
                print(f"Prioridade no chão: {priority[0]}! Pegando até sumir.")
                for _ in range(5):
                    tap(win, "hand", execute)
                    time.sleep(1.2)
                    if priority[0] not in detect(win, templates):
                        break
                last_fp, last_change = "", time.time()
                continue
            if "loot" in seen:
                # Vários loots no chão: aperta a mãozinha em sequência,
                # não só uma vez entre ataques.
                for _ in range(4):
                    tap(win, "hand", execute)
                    time.sleep(1.2)
                    if "loot" not in detect(win, templates):
                        break
                last_fp, last_change = "", time.time()
                continue
            tap(win, "sword", execute)
            time.sleep(2.5)
            if hand_cooldown > 0:
                hand_cooldown -= 1
                print("Loot provavelmente de outro jogador: "
                      "não insisto na mãozinha neste ciclo.")
            else:
                # Coleta em rajada: 4 tentativas seguidas para pegar todo o
                # loot do chão (inclusive morango) antes de voltar a atacar,
                # em vez de pegar um item e perder o resto no ciclo seguinte.
                for attempt in range(4):
                    tap(win, "hand", execute)
                    if attempt < 3:
                        time.sleep(0.9)
            if execute:
                fp = center_fingerprint(win)
                if fp != last_fp:
                    # Cena mudou (combate, loot, monstro): zera a contagem.
                    last_fp, last_change = fp, time.time()
                    moves_without_combat = 0
                    unchanged_cycles = 0
                else:
                    unchanged_cycles += 1
                    if unchanged_cycles >= 2 and hand_cooldown == 0:
                        # Tentou pegar e nada mudou: loot protegido de outro
                        # jogador ("Cannot pick up the item yet"). Para de
                        # insistir, segue o ciclo e tenta de novo depois,
                        # em vez de ficar parado martelando a mãozinha.
                        hand_cooldown = 3
                        unchanged_cycles = 0
                        print("Nada mudou após tentar pegar: pausando a "
                              "mãozinha por 3 ciclos e seguindo o jogo.")
                if time.time() - last_patrol >= patrol_seconds:
                    # Patrulha: mesmo com monstro sobrando, anda para outra
                    # direção de tempos em tempos, girando pelo contorno do
                    # mapa como um jogador real, em vez de ficar num canto só.
                    print("Patrulha: mudando de ponto do mapa.")
                    move(win, direction, execute)
                    direction += 1
                    last_patrol = time.time()
                    last_fp, last_change = "", time.time()
                elif time.time() - last_change >= idle_seconds:
                    print(f"Sem combate há {idle_seconds:g}s: teleportando.")
                    teleport(win, execute)
                    last_fp, last_change = "", time.time()
                    moves_without_combat = 0
                elif time.time() - last_change >= move_after:
                    # Parado sem achar monstro: anda para outra direção e
                    # procura lá, em vez de esperar o teleporte no mesmo canto.
                    move(win, direction, execute)
                    direction += 1
                    moves_without_combat += 1
                    last_fp = ""
                    # Mantém parte do tempo ocioso: se andar não resolver,
                    # o teleporte ainda acontece perto dos idle_seconds.
                    last_change = time.time() - move_after / 2
            time.sleep(2.5)
    except KeyboardInterrupt:
        print("\nParado pelo usuário.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["sword", "hand", "teleport", "move", "capture", "loop"])
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-supervised", action="store_true")
    parser.add_argument("--minutes", type=float, default=10.0)
    parser.add_argument("--idle-seconds", type=float, default=30.0,
                        help="sem combate por esse tempo: teleporta")
    parser.add_argument("--move-after", type=float, default=12.0,
                        help="sem combate por esse tempo: anda para outra direção")
    parser.add_argument("--vision", action="store_true",
                        help="liga o reconhecimento por imagem (desligado por padrão)")
    parser.add_argument("--patrol-seconds", type=float, default=45.0,
                        help="a cada esse tempo, anda para outro ponto do mapa")
    args = parser.parse_args()

    win = find_window()
    if args.command in ("sword", "hand"):
        tap(win, args.command, args.execute)
    elif args.command == "teleport":
        teleport(win, args.execute)
    elif args.command == "move":
        move(win, 0, args.execute)
    elif args.command == "capture":
        capture(win)
    else:
        if args.execute and not args.confirm_supervised:
            raise SystemExit("Loop real exige --confirm-supervised (monitorando a tela).")
        run_loop(win, args.execute, args.minutes, args.idle_seconds,
                 args.move_after, vision=args.vision,
                 patrol_seconds=args.patrol_seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
