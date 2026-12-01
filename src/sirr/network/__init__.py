"""UDP reception. Independent of decoding and presentation."""

from sirr.network.packet import RawPacket
from sirr.network.receiver import MAX_DATAGRAM_SIZE, UdpReceiver

__all__ = ["MAX_DATAGRAM_SIZE", "RawPacket", "UdpReceiver"]
