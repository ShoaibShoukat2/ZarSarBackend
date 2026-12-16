import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import CompanySettings, Courier, Order, ParcelDelivery, ParcelEvent
from .services import notify

STALE_AFTER = timedelta(minutes=2)
HISTORY_KEYS = {
    'transactionStatusHistory', 'checkpoints', 'Tracking Detail', 'tracking_details',
    'trackingHistory', 'history', 'details', 'events',
}
STATUS_KEYS = ('transactionStatusMessage', 'status', 'Status', 'activity', 'Activity')
WHEN_KEYS = ('updatedAt', 'datetime', 'dateTime', 'Activity_Date', 'activity_date', 'time', 'date')
DETAIL_KEYS = ('detail', 'remarks', 'message')
LOCATION_KEYS = ('location', 'city', 'destination', 'currentLocation', 'current_location', 'Reciever_Name')
HEAD_KEYS = ('transactionStatus', 'booked_packet_status', 'current_status', 'order_status', 'shipment_status')

TRACKING_PAGES = {
    Courier.TCS: 'https://www.tcsexpress.com/track/{id}',
    Courier.LEOPARDS: 'https://www.leopardscourier.com/tracking?track={id}',
    Courier.POSTEX: 'https://postex.pk/tracking?trackingNo={id}',
    Courier.TRAX: 'https://sonic.pk/tracking?tracking_number={id}',
    Courier.MP: 'https://www.mulphilog.com/tracking?consignment={id}',
    Courier.DAEWOO: 'https://fastex.com.pk/tracking?cn={id}',
    Courier.POST: 'https://ep.gov.pk/track.xhtml',
}

ORDER_TARGET = {
    'Booked': 'packed',
    'In Transit': 'dispatched',
    'Out for Delivery': 'dispatched',
    'Delivered': 'delivered',
}
ORDER_RANK = {
    'pending_payment': 0,
    'under_review': 1,
    'approved': 2,
    'packed': 3,
    'dispatched': 4,
    'delivered': 5,
}


class TrackError(Exception):
    pass


def courier_choices():
    return [{'value': value, 'label': label} for value, label in Courier.choices]


def tracking_url(user):
    template = TRACKING_PAGES.get(user.courier)
    if not template or not user.parcel_tracking_id:
        return ''
    return template.format(id=urllib.parse.quote(user.parcel_tracking_id))


def classify(text):
    raw = ' '.join(str(text or '').lower().split())
    if not raw:
        return ''
    if 'return' in raw or 'undeliver' in raw:
        return 'Returned'
    if 'deliver' in raw and 'out' not in raw:
        return 'Delivered'
    if 'out for' in raw or raw == 'ofd' or 'rider' in raw:
        return 'Out for Delivery'
    if any(word in raw for word in ('transit', 'depart', 'arriv', 'shipped', 'forward')):
        return 'In Transit'
    if any(word in raw for word in ('book', 'pick', 'manifest', 'lodg', 'creat', 'ready')):
        return 'Booked'
    return ''


def parcel_payload(user):
    confirmed = user.parcel_confirmed_at is not None
    return {
        'tracking_id': user.parcel_tracking_id,
        'courier': user.courier,
        'courier_label': user.get_courier_display() if user.courier else '',
        'status': user.parcel_status,
        'location': user.parcel_location,
        'checked_at': user.parcel_checked_at,
        'note': '' if confirmed else user.parcel_sync_note,
        'tracking_url': '' if confirmed else tracking_url(user),
        'tracking_open': not confirmed,
        'delivered': user.parcel_status == 'Delivered' and not confirmed,
        'confirmed_at': user.parcel_confirmed_at,
        'history': [] if confirmed else [
            {
                'status': event.status,
                'detail': event.detail,
                'location': event.location,
                'happened_at': event.happened_at,
            }
            for event in user.parcel_events.all()
        ],
    }


def dispatch_row(user):
    tier = user.selected_tier
    return {
        'id': user.id,
        'full_name': user.full_name,
        'email': user.email,
        'phone': user.phone,
        'city': user.city,
        'tier_name': f'{tier.name} · {tier.volume_ml}ML' if tier else '',
        'approved_at': user.approved_at,
        'parcel_tracking_id': user.parcel_tracking_id,
        'courier': user.courier,
        'parcel_status': user.parcel_status,
        'parcel_location': user.parcel_location,
        'parcel_sync_note': user.parcel_sync_note,
        'parcel_checked_at': user.parcel_checked_at,
        'parcel_confirmed_at': user.parcel_confirmed_at,
    }


def recent_deliveries(limit=40):
    rows = ParcelDelivery.objects.select_related('user').order_by('-confirmed_at')[:limit]
    return [
        {
            'id': row.id,
            'full_name': row.user.full_name,
            'email': row.user.email,
            'tracking_id': row.tracking_id,
            'courier': dict(Courier.choices).get(row.courier, row.courier),
            'location': row.location,
            'confirmed_at': row.confirmed_at,
        }
        for row in rows
    ]


def confirm_receipt(user):
    if user.parcel_confirmed_at:
        raise TrackError('This parcel is already confirmed.')
    if not user.parcel_tracking_id:
        raise TrackError('There is no parcel to confirm.')
    if user.parcel_status != 'Delivered':
        raise TrackError('Confirm receipt after the courier marks the parcel delivered.')
    history = [
        {
            'status': event.status,
            'detail': event.detail,
            'location': event.location,
            'happened_at': event.happened_at.isoformat() if event.happened_at else None,
        }
        for event in user.parcel_events.all()
    ]
    confirmed_at = timezone.now()
    ParcelDelivery.objects.create(
        user=user,
        tracking_id=user.parcel_tracking_id,
        courier=user.courier,
        status=user.parcel_status or 'Delivered',
        location=user.parcel_location,
        history=history,
        confirmed_at=confirmed_at,
    )
    user.parcel_confirmed_at = confirmed_at
    user.save(update_fields=['parcel_confirmed_at'])
    notify(user, 'Parcel received', f'You confirmed receipt of parcel {user.parcel_tracking_id}.')
    return user


def sync_parcel(user, force=False):
    if user.parcel_confirmed_at or not user.parcel_tracking_id or not user.courier:
        return user
    if (
        not force
        and user.parcel_checked_at
        and timezone.now() - user.parcel_checked_at < STALE_AFTER
    ):
        return user
    previous = user.parcel_status
    try:
        result = fetch_tracking(user.courier, user.parcel_tracking_id)
    except TrackError as exc:
        user.parcel_sync_note = str(exc)[:240]
        user.parcel_checked_at = timezone.now()
        user.save(update_fields=['parcel_sync_note', 'parcel_checked_at'])
        return user

    events = result['events']
    headline = result['status'] or (events[0]['status'] if events else '')
    with transaction.atomic():
        user.parcel_events.all().delete()
        ParcelEvent.objects.bulk_create([
            ParcelEvent(
                user=user,
                status=item['status'][:40],
                detail=(item.get('detail') or '')[:240],
                location=(item.get('location') or '')[:160],
                happened_at=item.get('happened_at'),
            )
            for item in events
        ])
        user.parcel_status = headline[:40]
        user.parcel_location = (result.get('location') or '')[:160]
        user.parcel_sync_note = result.get('note') or ''
        user.parcel_checked_at = timezone.now()
        user.save(update_fields=['parcel_status', 'parcel_location', 'parcel_sync_note', 'parcel_checked_at'])
        _advance_order(user, headline)
    if headline and headline != previous and not (previous == '' and headline == 'Booked'):
        notify(user, 'Parcel update', f'Your parcel is now {headline}.')
    return user


def fetch_tracking(courier, tracking_id):
    company = CompanySettings.load()
    tracking_id = tracking_id.strip()
    if courier == Courier.POSTEX:
        token = (os.environ.get('POSTEX_TOKEN') or company.postex_token or '').strip()
        if not token:
            raise TrackError('Add the PostEx token in House settings to load live statuses.')
        payload = _request_json(
            f'https://api.postex.pk/services/integration/api/order/v1/track-order/{urllib.parse.quote(tracking_id)}',
            headers={'token': token, 'Accept': 'application/json'},
        )
        return _from_payload(payload)
    if courier == Courier.TCS:
        token = (os.environ.get('TCS_TOKEN') or company.tcs_token or '').strip()
        if not token:
            raise TrackError('Add the TCS token in House settings to load live statuses.')
        payload = _request_json(
            'https://connect.tcscourier.com/tracking/api/tracking/getTrackingDetails?consignmentNo='
            + urllib.parse.quote(tracking_id),
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'},
        )
        return _from_payload(payload)
    if courier == Courier.LEOPARDS:
        key = (os.environ.get('LEOPARDS_API_KEY') or company.leopards_api_key or '').strip()
        password = (os.environ.get('LEOPARDS_API_PASSWORD') or company.leopards_api_password or '').strip()
        if not key or not password:
            raise TrackError('Add the Leopards API key and password in House settings to load live statuses.')
        body = urllib.parse.urlencode({
            'api_key': key,
            'api_password': password,
            'track_numbers': tracking_id,
        }).encode()
        payload = _request_json(
            'https://merchantapi.leopardscourier.com/api/trackBookedPacket/format/json/',
            method='POST',
            headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
            body=body,
        )
        if str(payload.get('status')) in {'0', 'false', 'False'}:
            raise TrackError(str(payload.get('error') or 'Leopards could not find this tracking ID.')[:240])
        return _from_payload(payload)
    if courier == Courier.TRAX:
        token = (os.environ.get('TRAX_API_KEY') or company.trax_api_key or '').strip()
        if not token:
            raise TrackError('Add the Trax API key in House settings to load live statuses.')
        header = token if token.lower().startswith('bearer ') else token
        payload = _request_json(
            'https://sonic.pk/api/shipment/track?tracking_number=' + urllib.parse.quote(tracking_id),
            headers={'Authorization': header, 'Accept': 'application/json'},
        )
        return _from_payload(payload)
    if courier == Courier.MP:
        payload = _request_json(
            'https://mnpcourier.com/api/Tracking/ConsignmentDetail?consignmentNumber='
            + urllib.parse.quote(tracking_id),
        )
        parsed = _from_payload(payload)
        if not parsed['status'] and not parsed['events']:
            raise TrackError('M&P has no public record for this tracking ID yet.')
        return parsed
    raise TrackError('This courier has no open tracking API. The tracking ID is saved for the member.')


def _from_payload(payload):
    raw_events = []
    for item in _history_items(payload):
        if not isinstance(item, dict):
            continue
        status_text = _first(item, STATUS_KEYS)
        if not isinstance(status_text, str) or not status_text.strip():
            continue
        detail = _first(item, DETAIL_KEYS)
        location = _first(item, LOCATION_KEYS)
        label = classify(status_text) or status_text.strip()[:40]
        raw_events.append({
            'status': label,
            'detail': status_text.strip() if label != status_text.strip() else (str(detail).strip() if isinstance(detail, str) else ''),
            'location': str(location).strip()[:160] if isinstance(location, str) else '',
            'happened_at': _parse_when(_first(item, WHEN_KEYS)),
        })
    dated = [item for item in raw_events if item['happened_at']]
    undated = [item for item in raw_events if not item['happened_at']]
    dated.sort(key=lambda item: item['happened_at'], reverse=True)
    events = dated + undated
    headline = classify(_headline_text(payload)) or (events[0]['status'] if events else '')
    if headline and headline not in {item['status'] for item in events}:
        events.insert(0, {'status': headline, 'detail': '', 'location': '', 'happened_at': None})
    location = next((item['location'] for item in events if item.get('location')), '')
    note = '' if events or headline else 'The courier has not posted a status for this tracking ID yet.'
    return {'status': headline, 'location': location, 'events': events[:30], 'note': note}


def _headline_text(payload):
    found = []

    def visit(node, depth):
        if depth > 4 or not isinstance(node, dict):
            return
        for key in HEAD_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                found.append(value.strip())
        for value in node.values():
            if isinstance(value, dict):
                visit(value, depth + 1)

    if isinstance(payload, dict):
        visit(payload, 0)
    return found[0] if found else ''


def _history_items(payload):
    found = []

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in HISTORY_KEYS and isinstance(value, list):
                    found.extend(value)
                else:
                    visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(payload)
    return found


def _first(node, keys):
    for key in keys:
        value = node.get(key)
        if value not in (None, ''):
            return value
    return None


def _parse_when(value):
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.get_current_timezone())
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip().replace('Z', '+00:00')
    parsed = parse_datetime(text)
    if parsed is None and len(text) >= 10:
        for fmt in ('%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S', '%d-%m-%Y %H:%M:%S', '%d/%m/%Y %I:%M %p'):
            try:
                parsed = datetime.strptime(text[:19], fmt)
                break
            except ValueError:
                parsed = None
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _request_json(url, method='GET', headers=None, body=None):
    request = urllib.request.Request(
        url,
        data=body,
        headers={'User-Agent': 'ZarSar', **(headers or {})},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw = response.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        raise TrackError(f'The courier rejected the lookup ({exc.code}).') from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TrackError('The courier tracking service could not be reached.') from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TrackError('The courier did not return tracking data.') from exc
    if not isinstance(data, (dict, list)):
        raise TrackError('The courier did not return tracking data.')
    return data


def _advance_order(user, headline):
    target = ORDER_TARGET.get(headline)
    if not target:
        return
    order = Order.objects.filter(user=user).exclude(status='rejected').order_by('-id').first()
    if order is None:
        return
    if ORDER_RANK.get(target, 0) <= ORDER_RANK.get(order.status, 0):
        return
    order.status = target
    order.save(update_fields=['status', 'updated_at'])
