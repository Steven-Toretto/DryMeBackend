"""
Where an order is allowed to go next, when the SHOP changes its status.

    pending -> confirmed -> picked_up -> washing -> completed -> out_for_delivery -> delivered
                  \\______________________^                  \\________________________^
                  (picking up and sending back are optional steps)

  picked_up         the laundry has been collected from the customer (by the shop's rider, for now set by the shop)
  completed         washed and ready to go back
  out_for_delivery  on its way back to the customer
  delivered         the customer has it again

Everything that worked before still works (e.g. confirmed -> washing, or pending -> completed). The new
rules only stop an order moving backwards once it has been picked up or washed, and keep the delivery steps in order.
"""

OWNER_SETTABLE = (
    "pending", "confirmed", "picked_up", "washing", "completed", "out_for_delivery", "delivered",
)

# status -> the timestamp field filled in the first time an order reaches it
STAMPS = {
    "confirmed": "confirmed_at",
    "picked_up": "picked_up_at",
    "washing": "washing_at",
    "completed": "completed_at",
    "out_for_delivery": "out_for_delivery_at",
    "delivered": "delivered_at",
}

# Once the laundry is with the shop (or past that) the customer can no longer cancel and the shop can no longer decline.
LAUNDRY_WITH_SHOP = ("picked_up", "washing", "completed", "out_for_delivery", "delivered")


def transition_error(order, new_status):
    """A sentence explaining why the shop can't move this order to new_status, or None when it can."""
    current = order.status

    if new_status not in OWNER_SETTABLE:
        return "Invalid status"

    if current == "delivered":
        return "This order has already been delivered"

    if new_status == "picked_up":
        if current == "pending":
            return "Accept the order before marking the laundry as picked up."
        if current != "confirmed":
            return "The laundry has already been picked up."
    elif new_status == "out_for_delivery":
        if current != "completed":
            return "Finish washing before sending the laundry back."
    elif new_status == "delivered":
        if current not in ("completed", "out_for_delivery"):
            return "The laundry has to be washed before it can be delivered."
    else:
        # pending / confirmed / washing / completed
        if current in ("completed", "out_for_delivery"):
            return "This order is already completed"
        if current == "picked_up" and new_status in ("pending", "confirmed"):
            return "The laundry has already been picked up."

    return None