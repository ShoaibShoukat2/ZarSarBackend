from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = 'ZarSar Atelier'
admin.site.site_title = 'ZarSar'
admin.site.index_title = 'House desk'

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('shop.urls')),
]

if settings.DEBUG or settings.SERVE_MEDIA:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
