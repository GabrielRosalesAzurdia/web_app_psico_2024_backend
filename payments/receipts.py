import io
import uuid

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

# Issue #142: revision y compresion del comprobante de pago antes de
# guardarlo. Lo usan el personal (aqui) y el link del paciente (#144).

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB antes de comprimir
ALLOWED_FORMATS = {'JPEG', 'PNG'}
# Una foto de telefono anda por 12-50 millones de pixeles. Mas que esto no
# es un comprobante: es una "bomba" (archivo chico que al abrirse ocupa
# gigas de memoria). Se revisa con el encabezado, antes de abrirla entera.
MAX_PIXELS = 60_000_000
MAX_SIDE = 1600
JPEG_QUALITY = 75


def compress_receipt(uploaded):
    """Revisa que sea un JPG o PNG real y lo devuelve como JPEG chico y sin
    EXIF (ContentFile). Si no sirve, lanza ValidationError."""
    if uploaded.size > MAX_UPLOAD_BYTES:
        raise ValidationError('El comprobante no puede pesar mas de 10 MB.')

    # 1. Que sea de verdad una imagen JPG o PNG. Pillow mira el contenido,
    #    no la extension: un .exe renombrado a .jpg no pasa.
    try:
        with Image.open(uploaded) as probe:
            image_format = probe.format
            width, height = probe.size
            probe.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise ValidationError('El archivo no es una imagen valida.')
    if image_format not in ALLOWED_FORMATS:
        raise ValidationError('El comprobante debe ser una imagen JPG o PNG.')
    if width * height > MAX_PIXELS:
        raise ValidationError('La imagen es demasiado grande.')

    # 2. verify() deja la imagen inservible: se vuelve a abrir para leerla.
    uploaded.seek(0)
    try:
        with Image.open(uploaded) as image:
            image.load()  # una imagen cortada o danada falla aqui
            # Endereza la foto segun como se tomo con el telefono.
            image = ImageOps.exif_transpose(image)
    except (Image.DecompressionBombError, OSError, SyntaxError):
        raise ValidationError('El archivo no es una imagen valida.')

    # 3. JPEG no tiene transparencia: un PNG transparente va sobre blanco.
    if image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info):
        image = image.convert('RGBA')
        background = Image.new('RGB', image.size, (255, 255, 255))
        background.paste(image, mask=image.getchannel('A'))
        image = background
    else:
        image = image.convert('RGB')

    # 4. Achica (nunca agranda) a 1600 px de lado, manteniendo la forma.
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)

    # 5. Guarda como JPEG. Sin pasar exif= al guardar, el EXIF (ubicacion
    #    GPS, modelo del telefono, fecha) NO se copia.
    output = io.BytesIO()
    image.save(output, format='JPEG', quality=JPEG_QUALITY, optimize=True)
    return ContentFile(output.getvalue(), name=f'{uuid.uuid4().hex}.jpg')
