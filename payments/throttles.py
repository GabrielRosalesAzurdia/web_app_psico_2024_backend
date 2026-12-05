import hashlib

from django.core.cache import caches
from rest_framework.exceptions import Throttled
from rest_framework.throttling import SimpleRateThrottle

# Issue #144 (#158): limites de intentos de la pagina publica del paciente
# (sin login). Los contadores van en la cache 'throttle' (una tabla de la
# base de datos, ver CACHES en settings): el servidor corre con varios
# procesos y si cada uno contara en su memoria el limite real seria varias
# veces mayor. La IP la saca DRF con NUM_PROXIES (settings) para que nadie
# se salte el limite inventando el encabezado X-Forwarded-For.
# Los limites no son muy estrictos: muchos celulares de la misma compania
# comparten IP, y el tope de 5 comprobantes por pago ya protege el disco.


class _PublicLinkThrottle(SimpleRateThrottle):
    cache = caches['throttle']
    methods = ()  # metodos HTTP que cuenta este limite

    def allow_request(self, request, view):
        if request.method not in self.methods:
            return True
        return super().allow_request(request, view)

    def get_ident_for(self, request, view):
        return self.get_ident(request)  # por IP

    def get_cache_key(self, request, view):
        return self.cache_format % {
            'scope': self.scope, 'ident': self.get_ident_for(request, view)}


class PublicLinkViewThrottle(_PublicLinkThrottle):
    # Abrir la pagina: 60 por minuto por IP.
    scope = 'public_link_view'
    rate = '60/min'
    methods = ('GET',)


class PublicLinkSendThrottle(_PublicLinkThrottle):
    # Enviar (confirmar / subir comprobante): 10 por hora por IP.
    scope = 'public_link_send'
    rate = '10/hour'
    methods = ('POST',)


class PublicLinkSendPerLinkThrottle(_PublicLinkThrottle):
    # Enviar: 10 por hora por link, aunque cambien de IP.
    scope = 'public_link_send_token'
    rate = '10/hour'
    methods = ('POST',)

    def get_ident_for(self, request, view):
        # Hash del token: el token no se guarda tal cual en la cache.
        return hashlib.sha256(view.kwargs['token'].encode()).hexdigest()[:32]


class PublicThrottled(Throttled):
    # El 429 en espanol (el proyecto esta en en-us y DRF lo daria en ingles).
    default_detail = 'Demasiados intentos. Espera un momento y vuelve a intentarlo.'
    extra_detail_singular = 'Puedes intentarlo de nuevo en {wait} segundo.'
    extra_detail_plural = 'Puedes intentarlo de nuevo en {wait} segundos.'
