/* ganss_open_driver_internal.h —— 库内部共享的辅助声明（不对外暴露）。 */
#ifndef GANSS_OPEN_DRIVER_INTERNAL_H
#define GANSS_OPEN_DRIVER_INTERNAL_H

#include "ganss_open_driver.h"

/* protocol.c */
void ganss_open_driver_make_payload(uint8_t out[64], uint8_t opcode,
                        const uint8_t *params, size_t params_len);
int  ganss_open_driver_minimal_response_ok(const uint8_t resp[64]);
int  ganss_open_driver_usb_block_count(size_t data_len);
void ganss_open_driver_usb_upload_params(uint8_t out[8], int slot, int blocks);
int  ganss_open_driver_stream_packet_count(size_t data_len);
void ganss_open_driver_stream_header(uint8_t pkt[32], int slot, int count);
void ganss_open_driver_stream_data_packet(uint8_t pkt[32], int index,
                              const uint8_t *chunk, size_t chunk_len);

#endif /* GANSS_OPEN_DRIVER_INTERNAL_H */
