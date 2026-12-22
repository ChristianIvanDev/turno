import threading
import time
from collections import OrderedDict


class Limite:
    """Tope de peticiones por minuto y por IP, con una cubeta que se rellena poco a poco.

    Vive en la memoria de cada proceso. Con varias copias de la API, el tope va en el proxy.
    """

    def __init__(self, por_minuto: int, max_ips: int = 10_000):
        self.por_minuto = por_minuto
        self.max_ips = max_ips
        self.cubetas: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self.candado = threading.Lock()

    def permite(self, ip: str, ahora: float | None = None) -> bool:
        ahora = time.monotonic() if ahora is None else ahora
        with self.candado:
            fichas, antes = self.cubetas.pop(ip, (float(self.por_minuto), ahora))
            fichas = min(self.por_minuto, fichas + (ahora - antes) * self.por_minuto / 60)
            pasa = fichas >= 1
            self.cubetas[ip] = (fichas - 1 if pasa else fichas, ahora)
            while len(self.cubetas) > self.max_ips:
                self.cubetas.popitem(last=False)
            return pasa
