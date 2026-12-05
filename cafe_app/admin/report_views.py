"""View báo cáo doanh thu ngày/tháng và tỷ lệ món bán (Huy, tuần 2). Chỉ đọc."""
from flask import flash, request
from flask_admin import BaseView, expose

from ..services import reports as rep
from ..services.inventory import vn_today
from .views import AdminAccessMixin, _vnd


class RevenueReportView(AdminAccessMixin, BaseView):

    @expose("/")
    def index(self):
        kind = request.args.get("kind", rep.PERIOD_DAY)
        if kind not in (rep.PERIOD_DAY, rep.PERIOD_MONTH):
            kind = rep.PERIOD_DAY
        value = request.args.get("month" if kind == rep.PERIOD_MONTH else "date", "")
        today = vn_today()
        try:
            period = rep.parse_period(kind, value, today=today)
        except rep.ReportError as error:
            flash(f"{error.message} Đang hiển thị kỳ hiện tại.", "warning")
            period = rep.parse_period(kind, "", today=today)

        month = period.month
        share = rep.item_share(month)
        return self.render(
            "admin/reports.html",
            period=period, month=month, kind=kind, today=today,
            summary=rep.revenue_summary(period),
            daily=rep.daily_breakdown(period) if kind == rep.PERIOD_MONTH else [],
            share=share,
            chart_data={
                "labels": [i["name"] for i in share["items"]],
                "quantities": [i["quantity"] for i in share["items"]],
                "percents": [i["percent"] for i in share["items"]],
            },
            vnd=_vnd,
        )
