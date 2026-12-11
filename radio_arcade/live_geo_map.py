"""Shared lightweight Qt world-map painter for Arcade Live geography.

Uses the already bundled schematic World Conquest coastlines; the four
markers use the more precise Geo Challenge reference coordinates. No network,
map tiles, external data or RF framing changes are required.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QPainterPath, QPen, QPolygonF, QLinearGradient

from .games.world_geo import region_polygon_parts
from .live_geography import PALETTE, grey_line_points


def point_xy(lat,lon,rect):
    return QPointF(rect.left()+(float(lon)+180)/360*rect.width(),
                   rect.top()+(90-float(lat))/180*rect.height())


def marker_from_xy(x,y,rect,markers,*,max_distance_px=34):
    """Only a deliberate click near an A-D marker selects an answer."""
    found=[]
    for i,m in enumerate(markers):
        pt=point_xy(m['lat'],m['lon'],rect)
        distance=(pt.x()-x)**2+(pt.y()-y)**2
        if distance<=max_distance_px**2:found.append((distance,chr(65+i)))
    return min(found)[1] if found else None


def paint_geo_map(p,rect,markers,*,reveal=None,selected=None,show_labels=True,show_grey_line=False,grey_line=None):
    """Paint a self-contained map rectangle; never infer correct answer."""
    p.save()
    p.setRenderHint(p.RenderHint.Antialiasing,True)
    border=QColor('#43647F')
    p.setPen(QPen(border,1.4))
    sea=QLinearGradient(rect.topLeft(),rect.bottomRight())
    sea.setColorAt(0,QColor('#102F48'));sea.setColorAt(1,QColor('#082135'))
    p.setBrush(sea)
    p.drawRoundedRect(rect,16,16)
    p.setClipRect(rect.adjusted(2,2,-2,-2))
    p.setPen(QPen(QColor('#315A6D'),.8))
    for lon in range(-150,181,30):
        a=point_xy(-90,lon,rect);b=point_xy(90,lon,rect)
        p.drawLine(a,b)
    for lat in range(-60,91,30):
        a=point_xy(lat,-180,rect);b=point_xy(lat,180,rect)
        p.drawLine(a,b)
    # This map is deliberately a schematic geographical guide, not a
    # navigational or legal-border reference.
    p.setPen(QPen(QColor('#366E79'),.8))
    p.setBrush(QColor('#1D585B'))
    for territory in region_polygon_parts():
        for ring in territory:
            points=[point_xy(lat,lon,rect) for lon,lat in ring]
            if len(points)>=3:
                p.drawPolygon(QPolygonF(points))
    if show_grey_line:
        pts = grey_line if grey_line is not None else grey_line_points()
        if len(pts) >= 2:
            path = QPainterPath()
            first = point_xy(pts[0][0], pts[0][1], rect)
            path.moveTo(first)
            for lat, lon in pts[1:]:
                cur = point_xy(lat, lon, rect)
                if abs(cur.x() - path.currentPosition().x()) < rect.width() * 0.5:
                    path.lineTo(cur)
                else:
                    path.moveTo(cur)
            p.setPen(QPen(QColor('#FFCB67'), 2.0, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
    for i,m in enumerate(markers[:4]):
        letter=m.get('letter',chr(65+i))
        colour=QColor(PALETTE[i])
        pt=point_xy(m['lat'],m['lon'],rect)
        active=selected==letter or reveal==i
        if active:
            p.setBrush(QColor(70,231,182,55) if reveal==i else QColor(colour.red(),colour.green(),colour.blue(),54))
            p.setPen(QPen(colour,2))
            p.drawEllipse(pt,27,27)
        # Dark concentric pin provides legible labels even on land.
        p.setBrush(QColor('#081926'))
        p.setPen(QPen(colour,3))
        p.drawEllipse(pt,17,17)
        p.setPen(QPen(QColor('#03121E'),1))
        p.setBrush(colour)
        p.drawEllipse(pt,13,13)
        font=QFont('DejaVu Sans',12);font.setBold(True)
        p.setFont(font);p.setPen(QColor('#061C27'))
        p.drawText(QRectF(pt.x()-14,pt.y()-14,28,28),Qt.AlignmentFlag.AlignCenter,letter)
    p.restore()
