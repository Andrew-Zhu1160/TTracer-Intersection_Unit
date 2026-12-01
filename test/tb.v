`default_nettype none
//the unit test around this specific module, not top module
//the external device this module talk to will be mocked
//according to their intended behavior
`timescale 1ns / 1ps

/* Unit testbench for intersection_unit. Cocotb drives these wires from test.py.
*/
module tb_intersection_unit ();

  // Dump the signals to a VCD file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.vcd");
    $dumpvars(0, tb_intersection_unit);
    #1;
  end

  reg         clk;
  reg         rst_n;
  reg         start;
  wire        done;
  wire        hit;
  wire        hit_ground;
  wire [47:0] hit_point;
  wire [47:0] n;
  wire        checker_bit;
  wire [8:0]  hit_addr;
  wire        hit_flip;

  // Debug variables
  wire [1:0]  state_q;
  wire [1:0]  state_d;
  wire [1:0]  sram_state_q;
  wire [1:0]  sram_state_d;
  wire [1:0]  dec_state_q;
  wire [1:0]  dec_state_d;
  wire [4:0]  calc_stage_q;
  wire [4:0]  calc_stage_d;
  wire [8:0]  dbg_obj_addr;
  wire [6:0]  dbg_obj_cnt;

  reg [47:0]  ray_origin;
  reg [47:0]  ray_dir;
  reg [4:0]   bv_count;

  wire [8:0]  sram_addr;
  wire        sram_rd;
  reg [15:0]  sram_data;
  reg         sram_valid;

  wire        req_valid;
  wire [101:0] req_op;
  reg         req_ready;
  reg         resp_valid;
  reg [47:0]  resp_result;
  wire        resp_ready;

  // Upstream RTL exposes macro and SRAM channels as SystemVerilog interfaces.
  // These bridge instances preserve the flat signal names used by cocotb tests.
  macro_if macro();
  sram_rd_if sram();

  assign req_valid     = macro.req_valid;
  assign req_op        = macro.req_op;
  assign macro.req_ready = req_ready;
  assign macro.resp_valid = resp_valid;
  assign macro.resp_result = resp_result;
  assign resp_ready    = macro.resp_ready;

  assign sram_addr     = sram.req_raddr;
  assign sram_rd       = sram.req_valid;
  assign sram.req_ready = 1'b1;
  assign sram.resp_rdata = sram_data;
  assign sram.resp_valid = sram_valid;
  assign sram.resp_ready = 1'b1;

  intersection_unit iu (
      .clk        (clk),
      .rst_n      (rst_n),
      .start      (start),
      .done       (done),
      .hit        (hit),
      .hit_ground (hit_ground),
      .hit_point  (hit_point),
      .n          (n),
      .checker_bit(checker_bit),
      .hit_addr   (hit_addr),
      .hit_flip   (hit_flip),
      .ray_origin (ray_origin),
      .ray_dir    (ray_dir),
      .bv_count   (bv_count),
      .macro      (macro),
      .sram       (sram),

      // Debug variables
      .state_q    (state_q),
      .state_d    (state_d),
      .sram_state_q (sram_state_q),
      .sram_state_d (sram_state_d),
      .dec_state_q  (dec_state_q),
      .dec_state_d  (dec_state_d),
      .calc_stage_q (calc_stage_q),
      .calc_stage_d (calc_stage_d),
      .dbg_obj_addr (dbg_obj_addr),
      .dbg_obj_cnt  (dbg_obj_cnt)
  );

endmodule
