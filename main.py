import hid
import os
import time
import sys
from typing import Dict, List, Optional, Tuple

# Valores e protocolo portados de src/Infrastructure/System/SystemControlService.cs (TutzApp).
POLLING_MAP: Dict[int, List[int]] = {
    125:  [0x08, 0x4d],
    250:  [0x04, 0x51],
    500:  [0x02, 0x53],
    1000: [0x01, 0x54],
}

DPI_MAP = {
    800:  {'byte': 0x0f, 'aux': 0x37},
    1600: {'byte': 0x1f, 'aux': 0x17},
    3200: {'byte': 0x3f, 'aux': 0xd7},
    8000: {'byte': 0x9f, 'aux': 0x17},
}

VID = 0x25A7
PID = 0xFA7C

CMD_WRITE = 0x07         # escreve registradores: addr, len, dados
CMD_READ = 0x08          # pede leitura de registradores; a resposta vem como input report 0x09
CMD_HANDSHAKE = 0x03     # precede cada escrita
CMD_COMMIT = 0x04        # grava na memória persistente do mouse
REPLY_REPORT_ID = 0x09
VENDOR_PAGE = 0xFF00     # coleções de fabricante (a de controle fica aqui)
REPLY_PAGE = 0xFF01      # coleção que devolve as respostas
REPLY_TIMEOUT_MS = 300
WRITE_ATTEMPTS = 3

# Mensagens: chave -> (português, inglês). Idioma padrão é inglês; português só com locale pt-BR ou --lang=pt.
MSG = {
    'lang':          ("Idioma: {n}", "Language: {n}"),
    'lang_name':     ("Português", "English"),
    'no_device':     ("Dispositivo não encontrado (VID/PID não confere).", "Device not found (VID/PID mismatch)."),
    'reply_ok':      ("Interface de resposta: OK (valores serão lidos de volta para confirmação).",
                      "Reply interface: OK (values will be read back to confirm)."),
    'reply_fail':    ("Interface de resposta indisponível, valores não serão confirmados: {e}",
                      "Reply interface unavailable, values will not be confirmed: {e}"),
    'reply_missing': ("Interface de resposta não encontrada, valores não serão confirmados.",
                      "Reply interface not found, values will not be confirmed."),
    'ctrl_ok':       ("Interface de controle: {path}", "Control interface: {path}"),
    'ctrl_missing':  ("Nenhuma interface de controle aceitou feature reports.",
                      "No control interface accepted feature reports."),
    'state_noiface': ("Estado atual: não foi possível ler (interface de resposta indisponível).",
                      "Current state: could not read (reply interface unavailable)."),
    'state_noresp':  ("Estado atual: o mouse não respondeu à leitura.",
                      "Current state: the mouse did not answer the read."),
    'read_poll':     ("Lido da memória: polling [{b}] -> {v}", "Read from memory: polling [{b}] -> {v}"),
    'read_dpi':      ("Lido da memória: DPI [{b}] -> {v}", "Read from memory: DPI [{b}] -> {v}"),
    'unknown':       ("desconhecido", "unknown"),
    'sending_poll':  ("Enviando polling {hz} Hz -> bytes [{b}]", "Sending polling {hz} Hz -> bytes [{b}]"),
    'sending_dpi':   ("Enviando DPI {dpi} -> bytes [{b}]", "Sending DPI {dpi} -> bytes [{b}]"),
    'attempt':       ("{nome}: tentativa {n}/{N} (handshake, escrita e commit)",
                      "{nome}: attempt {n}/{N} (handshake, write and commit)"),
    'unconf_iface':  ("{nome}: enviado SEM confirmação (interface de resposta indisponível).",
                      "{nome}: sent WITHOUT confirmation (reply interface unavailable)."),
    'unconf_noresp': ("{nome}: enviado SEM confirmação (mouse não respondeu à leitura).",
                      "{nome}: sent WITHOUT confirmation (mouse did not answer the read)."),
    'readback':      ("{nome}: lido de volta [{lido}], esperado [{esp}]",
                      "{nome}: read back [{lido}], expected [{esp}]"),
    'confirmed':     ("{nome}: CONFIRMADO na memória do mouse.", "{nome}: CONFIRMED in mouse memory."),
    'ignored':       ("{nome}: firmware ignorou a escrita na tentativa {n}.",
                      "{nome}: firmware ignored the write on attempt {n}."),
    'not_accepted':  ("{nome} não foi aceito após {N} tentativas.", "{nome} was not accepted after {N} attempts."),
    'poll_done':     ("Polling aplicado.", "Polling applied."),
    'dpi_done':      ("DPI aplicado.", "DPI applied."),
    'err_poll':      ("Erro ao aplicar polling: {e}", "Error applying polling: {e}"),
    'err_dpi':       ("Erro ao aplicar DPI: {e}", "Error applying DPI: {e}"),
    'interactive':   ("Modo interativo (argumento ausente).", "Interactive mode (missing argument)."),
    'menu_poll':     ("Escolha a taxa de polling (1-4):", "Choose polling rate (1-4):"),
    'ask_poll':      ("Polling (1-4) [padrão 2]: ", "Polling (1-4) [default 2]: "),
    'menu_dpi':      ("Escolha o DPI:", "Choose DPI:"),
    'opt_dpi':       ("{i} → {d} DPI (principal {b:02x}, auxiliar {a:02x})",
                      "{i} → {d} DPI (main {b:02x}, aux {a:02x})"),
    'ask_dpi':       ("Escolha (1-{n}) [padrão 3]: ", "Choose (1-{n}) [default 3]: "),
    'conn_fail':     ("Falha na conexão. Verifique cabo/driver/interface.",
                      "Connection failed. Check cable/driver/interface."),
    'success':       ("Sucesso.", "Success."),
    'error_code':    ("Erro (código {c}).", "Error (code {c})."),
}

LANG = 'en'

def t(key: str, **kw) -> str:
    pt, en = MSG[key]
    return (pt if LANG == 'pt' else en).format(**kw)

def detectar_idioma() -> str:
    # Locale do Windows (ex.: "pt-BR"); fora do Windows, cai na variável LANG. Qualquer coisa que não seja pt-BR -> inglês.
    nome = ''
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
            nome = buf.value
    except Exception:
        nome = os.environ.get('LANG', '')
    return 'pt' if nome.lower().replace('_', '-').startswith('pt-br') else 'en'

def idioma_da_cli(argv) -> Optional[str]:
    for i, raw in enumerate(argv[1:], start=1):
        if raw.startswith('--lang='):
            valor = raw.split('=', 1)[1]
        elif raw == '--lang' and i + 1 < len(argv):
            valor = argv[i + 1]
        else:
            continue
        valor = valor.lower()
        if valor.startswith('pt'):
            return 'pt'
        if valor.startswith('en'):
            return 'en'
    return None

def checksum(report: List[int]) -> int:
    return (0x55 - sum(report[:16])) & 0xFF

def frame(cmd: int, addr: int = 0, length: int = 0, data=()) -> List[int]:
    r = [0x08, cmd, 0x00, 0x00, addr, length] + list(data)
    r += [0x00] * (16 - len(r))
    r.append(checksum(r))
    return r

def hexb(bs) -> str:
    return ' '.join(f'{b:02x}' for b in bs)

def enviar(dev, report: List[int]):
    # hid.send_feature_report devolve -1 em vez de levantar exceção quando a coleção recusa o report.
    n = dev.send_feature_report(report)
    if n != len(report):
        raise IOError(f"send_feature_report retornou {n} (esperado {len(report)})")

class FantechAria:
    def __init__(self):
        self.dev = None
        self.reply = None

    def preparar_sistema(self):
        os.system("taskkill /F /IM OemDrv.exe >nul 2>&1")
        time.sleep(0.5)

    def conectar(self) -> bool:
        interfaces = hid.enumerate(VID, PID)
        if not interfaces:
            print(t('no_device'))
            return False
        # A interface de resposta tem que ser aberta ANTES da de controle; na ordem inversa o mouse
        # não entrega as respostas de leitura (verificado no hardware).
        reply_path = next((i['path'] for i in interfaces if i['usage_page'] == REPLY_PAGE), None)
        if reply_path is not None:
            reply = hid.device()
            try:
                reply.open_path(reply_path)
                self.reply = reply
                print(t('reply_ok'))
            except Exception as e:
                print(t('reply_fail', e=e))
        else:
            print(t('reply_missing'))
        # A primeira interface com interface_number == 1 é o teclado (UsagePage 0x01, sem feature report).
        # Por isso testamos as coleções de fabricante com o handshake, que é o primeiro comando da sequência.
        for info in interfaces:
            if info['usage_page'] < VENDOR_PAGE or info['usage_page'] == REPLY_PAGE:
                continue
            dev = hid.device()
            try:
                dev.open_path(info['path'])
                enviar(dev, frame(CMD_HANDSHAKE))
            except Exception:
                dev.close()
                continue
            self.dev = dev
            print(t('ctrl_ok', path=info['path'].decode(errors='replace')[-60:]))
            return True
        print(t('ctrl_missing'))
        return False

    def fechar(self):
        for d in (self.dev, self.reply):
            try:
                if d is not None:
                    d.close()
            except Exception:
                pass

    def _ler(self, addr: int) -> Optional[List[int]]:
        enviar(self.dev, frame(CMD_READ, addr, 0x0A))
        deadline = time.monotonic() + REPLY_TIMEOUT_MS / 1000
        while (restante := deadline - time.monotonic()) > 0:
            resp = self.reply.read(64, max(1, int(restante * 1000)))
            if len(resp) >= 16 and resp[0] == REPLY_REPORT_ID and resp[1] == CMD_READ \
                    and resp[2] == 0 and resp[4] == addr:
                return resp[6:16]
        return None

    def ler_estado(self) -> Tuple[Optional[int], Optional[int]]:
        if self.reply is None:
            print(t('state_noiface'))
            return None, None
        low = self._ler(0x00)
        high = self._ler(0x0A)
        if low is None or high is None:
            print(t('state_noresp'))
            return None, None
        polling = next((hz for hz, v in POLLING_MAP.items() if low[:2] == v), None)
        dpi = next((d for d, v in DPI_MAP.items()
                    if high[2:6] == [v['byte'], v['byte'], 0x00, v['aux']]), None)
        print(t('read_poll', b=hexb(low[:2]), v=f"{polling} Hz" if polling else t('unknown')))
        print(t('read_dpi', b=hexb(high[2:6]), v=f"{dpi} DPI" if dpi else t('unknown')))
        return polling, dpi

    def _gravar(self, passos, addr: int, offset: int, esperado: List[int], nome: str):
        for tentativa in range(1, WRITE_ATTEMPTS + 1):
            print(t('attempt', nome=nome, n=tentativa, N=WRITE_ATTEMPTS))
            for report, delay_ms in passos:
                enviar(self.dev, report)
                time.sleep(delay_ms / 1000)
            if self.reply is None:
                print(t('unconf_iface', nome=nome))
                return
            dados = self._ler(addr)
            if dados is None:
                print(t('unconf_noresp', nome=nome))
                return
            lido = dados[offset:offset + len(esperado)]
            print(t('readback', nome=nome, lido=hexb(lido), esp=hexb(esperado)))
            if lido == esperado:
                print(t('confirmed', nome=nome))
                return
            print(t('ignored', nome=nome, n=tentativa))
        raise RuntimeError(t('not_accepted', nome=nome, N=WRITE_ATTEMPTS))

    def aplicar_polling(self, freq_hz: int):
        if freq_hz not in POLLING_MAP:
            raise ValueError(f"Polling {freq_hz}Hz not supported.")
        valor = POLLING_MAP[freq_hz]
        passos = [
            (frame(CMD_HANDSHAKE), 10),
            (frame(CMD_WRITE, 0x00, 0x02, valor), 20),
            (frame(CMD_COMMIT), 50),
        ]
        print(t('sending_poll', hz=freq_hz, b=hexb(valor)))
        try:
            self._gravar(passos, 0x00, 0, valor, f"Polling {freq_hz} Hz")
        except Exception as e:
            raise RuntimeError(t('err_poll', e=e))
        print(t('poll_done'))

    def aplicar_dpi(self, dpi_value: int):
        if dpi_value not in DPI_MAP:
            raise ValueError(f"DPI {dpi_value} not supported.")
        byte_main = DPI_MAP[dpi_value]['byte']
        byte_aux = DPI_MAP[dpi_value]['aux']
        valor = [byte_main, byte_main, 0x00, byte_aux]
        passos = [
            (frame(CMD_HANDSHAKE), 10),
            (frame(CMD_WRITE, 0x0C, 0x04, valor), 20),
            (frame(CMD_COMMIT), 10),
        ]
        print(t('sending_dpi', dpi=dpi_value, b=hexb(valor)))
        try:
            # Leitura em 0x0A: o byte 2 da resposta corresponde ao registrador 0x0C.
            self._gravar(passos, 0x0A, 2, valor, f"DPI {dpi_value}")
        except Exception as e:
            raise RuntimeError(t('err_dpi', e=e))
        print(t('dpi_done'))

#CLI: ACCEPTS --250 --3200 OR --poll=250 --dpi=3200 SYNTAX
def parse_args(argv) -> Tuple[Optional[int], Optional[int]]:
    polling = None
    dpi = None
    for raw in argv[1:]:
        if not raw:
            continue

        if raw.startswith('--') and raw[2:].isdigit():
            val = int(raw[2:])
            if val in POLLING_MAP:
                polling = val
                continue
            if val in DPI_MAP:
                dpi = val
                continue

        if raw.startswith('--') and '=' in raw:
            key, val = raw.lstrip('-').split('=', 1)
            if val.isdigit():
                n = int(val)
                if key in ('poll', 'polling') and n in POLLING_MAP:
                    polling = n
                    continue
                if key in ('dpi',) and n in DPI_MAP:
                    dpi = n
                    continue

        if raw in ('-p', '--poll') or raw in ('-d', '--dpi'):
            try:
                next_val = argv[argv.index(raw) + 1]
                if next_val.isdigit():
                    n = int(next_val)
                    if raw in ('-p', '--poll') and n in POLLING_MAP:
                        polling = n
                    if raw in ('-d', '--dpi') and n in DPI_MAP:
                        dpi = n
            except Exception:
                pass
    return polling, dpi

def escolher_polling_interativo() -> int:
    poll_map = {1:125, 2:250, 3:500, 4:1000}
    print(t('menu_poll'))
    for i, hz in poll_map.items():
        print(f" {i} → {hz} Hz")
    escolha = input(t('ask_poll')).strip() or "2"
    try:
        idx = int(escolha)
        hz = poll_map.get(idx, 250)
    except Exception:
        hz = 250
    return hz

def escolher_dpi_interativo() -> int:
    items = sorted(DPI_MAP.keys())
    print(t('menu_dpi'))
    for i, d in enumerate(items, start=1):
        e = DPI_MAP[d]
        print(" " + t('opt_dpi', i=i, d=d, b=e['byte'], a=e['aux']))
    escolha = input(t('ask_dpi', n=len(items))).strip() or "3"
    try:
        idx = int(escolha)
        dpi = items[idx-1]
    except Exception:
        dpi = items[2]
    return dpi

def main():
    global LANG
    LANG = idioma_da_cli(sys.argv) or ('pt' if detectar_idioma() == 'pt' else 'en')
    print(t('lang', n=t('lang_name')))

    polling_arg, dpi_arg = parse_args(sys.argv)

    if polling_arg is None or dpi_arg is None:
        print(t('interactive'))
        if polling_arg is None:
            polling_arg = escolher_polling_interativo()
        if dpi_arg is None:
            dpi_arg = escolher_dpi_interativo()

    drv = FantechAria()
    drv.preparar_sistema()

    if not drv.conectar():
        print(t('conn_fail'))
        sys.exit(2)

    exit_code = 0
    try:
        drv.ler_estado()
        try:
            drv.aplicar_polling(polling_arg)
        except Exception as e:
            print(e)
            exit_code = 3
        time.sleep(0.05)
        try:
            drv.aplicar_dpi(dpi_arg)
        except Exception as e:
            print(e)
            exit_code = 4
        if exit_code == 0:
            drv.ler_estado()
    finally:
        drv.fechar()
        if exit_code == 0:
            print(t('success'))
        else:
            print(t('error_code', c=exit_code))
        sys.exit(exit_code)

if __name__ == "__main__":
    main()
