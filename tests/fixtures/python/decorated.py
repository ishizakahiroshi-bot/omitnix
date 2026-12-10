"""Cancel an order from the customer screen."""

from auth import apply_visibility_filter, require_session
import auth


@require_session
@auth.apply_visibility_filter
def cancel(connection, order_id):
    connection.execute(
        "UPDATE orders SET status = %(status)s WHERE id = %(id)s",
        {"status": "cancelled", "id": order_id},
    )
    return connection.execute(
        "SELECT id, status FROM orders WHERE id = %(id)s", {"id": order_id}
    ).fetchone()


def describe(connection, order_id):
    sql = "SELECT id, total FROM audit_log WHERE order_id = %(id)s" % {"id": order_id}
    return connection.execute(sql).fetchone()
