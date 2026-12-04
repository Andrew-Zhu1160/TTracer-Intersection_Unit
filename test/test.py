# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import os
import math

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

from constant.fix_scene_config import (
    TEST_INTERSECTION_UNIT_GENERAL,
    TEST_SPHERE_HIT_INSIDE,
    TEST_SPHERE_HIT_OUTSIDE,
    TEST_SPHERE_MISS,
    TEST_TRIANGLE_HIT_FRONT,
    TEST_TRIANGLE_HIT_BACK,
    TEST_TRIANGLE_MISS,
    TEST_GROUND_HIT,
    TEST_GROUND_MISS,
    TEST_CLOSEST_WINS,
    TEST_MULTI_BV,
    TEST_OBJECT_ON_SURFACE,
)
from mocked_componenet.mock_rtu import MOCK_RTU
from mocked_componenet.mock_sram import MockSRAM
from utils.compute_expected_result import compute_expected_result
from utils.fixed_point import signed16

test_mode = os.environ.get("TEST_MODE", "FIXED")
LANE_EPS = 8

MAX_BV_CYCLES = 69
MAX_SPHERE_CYCLES = 100
MAX_TRI_CYCLES = 260
OVERHEAD_CYCLES = 30
CYCLE_ERROR_MARGIN = 1.05   # 5% error

def _unpack_zyx(bits48):
    bits48 = int(bits48) & ((1 << 48) - 1)
    x = signed16(bits48 & 0xFFFF)
    y = signed16((bits48 >> 16) & 0xFFFF)
    z = signed16((bits48 >> 32) & 0xFFFF)
    return (x, y, z)

def _assert_lanes_close(expected, dut_val, eps=LANE_EPS):
    exp = _unpack_zyx(expected)
    got = _unpack_zyx(dut_val)
    for e, g in zip(exp, got):
        assert abs(e - g) <= eps, (exp, got)

async def _reset_dut(dut):
    dut.start.value = 0
    dut.ray_origin.value = 0
    dut.ray_dir.value = 0
    dut.bv_count.value = 0
    dut.sram_data.value = 0
    dut.sram_valid.value = 0
    dut.req_ready.value = 0
    dut.resp_valid.value = 0
    dut.resp_result.value = 0

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)

def _assert_full_result(expected, dut):
    assert expected["hit"] == int(dut.hit.value)
    assert expected["hit_ground"] == int(dut.hit_ground.value)
    assert expected["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected["n"], int(dut.n.value))
    assert expected["checker"] == int(dut.checker_bit.value)
    assert expected["hit_flip"] == int(dut.hit_flip.value)

# Random mix scene helpers
def _count_random_primitives(sram, bv_num):
    """Count sphere and triangle words represented by the generated SRAM BVs."""
    sphere_count = 0
    triangle_count = 0

    for bv_index in range(bv_num):
        bv_addr = 17 + 5 * bv_index
        bv_w0 = int(sram[bv_addr])
        primitive_addr = (bv_w0 >> 7) & 0x1FF
        primitive_count = bv_w0 & 0x7F

        for _ in range(primitive_count):
            primitive_w0 = int(sram[primitive_addr])
            if primitive_w0 & 1:
                sphere_count += 1
                primitive_addr += 7
            else:
                triangle_count += 1
                primitive_addr += 12

    return sphere_count, triangle_count

def _random_cycle_limit(sram, bv_num):
    sphere_count, triangle_count = _count_random_primitives(sram, bv_num)
    estimated_cycles = (bv_num * MAX_BV_CYCLES + sphere_count * MAX_SPHERE_CYCLES + triangle_count * MAX_TRI_CYCLES + OVERHEAD_CYCLES)
    return math.ceil(estimated_cycles * CYCLE_ERROR_MARGIN), sphere_count, triangle_count

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_intersection_unit(dut):
    dut._log.info("Start intersection_unit_test")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, test_mode, TEST_INTERSECTION_UNIT_GENERAL)
    rtu = MOCK_RTU(dut, sram.bv_num, test_mode)
    cocotb.start_soon(sram.run(test_mode))
    ray_origin, ray_dir = await rtu.init_request(
        test_mode, TEST_INTERSECTION_UNIT_GENERAL
    )

    expected_result = compute_expected_result(
        sram.sram, (ray_origin, ray_dir), sram.bv_num
    )

    assert expected_result["hit"] == int(dut.hit.value)
    assert expected_result["hit_ground"] == int(dut.hit_ground.value)
    assert expected_result["hit_addr"] == int(dut.hit_addr.value)
    _assert_lanes_close(expected_result["hit_point"], int(dut.hit_point.value))
    _assert_lanes_close(expected_result["n"], int(dut.n.value))
    assert expected_result["checker"] == int(dut.checker_bit.value)
    assert expected_result["hit_flip"] == int(dut.hit_flip.value)

#--------------------- BASELINE STATE TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_no_bv(dut):
    dut._log.info("Start no_bv")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_INTERSECTION_UNIT_GENERAL)
    cocotb.start_soon(sram.run("FIXED"))
    MOCK_RTU(dut, sram.bv_num, "FIXED")

    dut.bv_count.value = 0
    # Start pulse 
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    # When bv_count == 0, wait for checkout and the ground macro-op.
    completed = False
    for _ in range(15):
        if int(dut.done.value) == 1:
            completed = True
            break
        await ClockCycles(dut.clk, 1)
    assert completed

    # state_q ends with S_IDLE 
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0


@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_bv_loop_progression(dut):
    dut._log.info("Start bv_loop_progression")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())

    sram = MockSRAM(dut, "FIXED", TEST_INTERSECTION_UNIT_GENERAL)
    cocotb.start_soon(sram.run("FIXED"))
    MOCK_RTU(dut, sram.bv_num, "FIXED")

    for bv_count in range(1, sram.bv_num + 1):
        await _reset_dut(dut)

        dut.bv_count.value = bv_count
        # Start pulse
        dut.start.value = 1
        await ClockCycles(dut.clk, 1)
        dut.start.value = 0

        # state_q starts with S_RTU_LOAD
        await ClockCycles(dut.clk, 1)
        assert int(dut.state_q.value) == 1
        assert int(dut.done.value) == 0

        # For bv_count > 0, state_q remains in the active BV walk while the loop is progressing
        seen_active = False
        seen_checkout = False
        completed = False
        for _ in range(bv_count * 80 + 50):
            if int(dut.state_q.value) == 2:
                seen_active = True
            if int(dut.state_d.value) == 3 or int(dut.state_q.value) == 3:
                seen_checkout = True
            if int(dut.done.value) == 1:
                completed = True
                break
            await ClockCycles(dut.clk, 1)

        assert completed
        assert seen_active
        assert seen_checkout

        # Finished processing, state_q should reach S_CHECKOUT or done should be asserted.
        assert int(dut.done.value) == 1

        # state_q ends with S_IDLE
        await ClockCycles(dut.clk, 2)
        assert int(dut.state_q.value) == 0

#--------------------- SPHERE TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_sphere_hit_outside(dut):
    dut._log.info("Start sphere_hit_outside")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_SPHERE_HIT_OUTSIDE)
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    cocotb.start_soon(sram.run("FIXED"))
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_SPHERE_HIT_OUTSIDE, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    # Outside-hit walk: BV test, outside sphere test, entry hit, and checkout
    seen_active = False
    seen_checkout = False
    completed = False

    # 69 (BV) + 94 (Sphere out) + ~2–5 (FSM)
    for _ in range(175):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_sphere_hit_inside(dut):
    dut._log.info("Start sphere_hit_inside")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_SPHERE_HIT_INSIDE)
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    cocotb.start_soon(sram.run("FIXED"))
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_SPHERE_HIT_INSIDE, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    # Inside-hit walk: BV test, sphere miss check, exit point, and checkout
    seen_active = False
    seen_checkout = False
    completed = False

    # 42 (BV inside) + 100 (Sphere in) + ~2–5 (FSM)
    for _ in range(180):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_sphere_miss(dut):
    dut._log.info("Start sphere_miss")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_SPHERE_MISS)
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    cocotb.start_soon(sram.run("FIXED"))
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_SPHERE_MISS, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    # Sphere miss: the offset fails the radius test before hit checkout
    seen_active = False
    seen_checkout = False
    completed = False

    # 69 (BV) + 49 (Sphere miss) + 3 or 19 (Ground) + ~5 (FSM)
    for _ in range(150):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

#--------------------- TRIANGLE TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_triangle_hit_front(dut):
    dut._log.info("Start triangle_hit_front")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_TRIANGLE_HIT_FRONT)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_TRIANGLE_HIT_FRONT, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    # 69 (BV) + 256 (Tri front) + ~2–5 (FSM)
    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(340):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results  
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_triangle_hit_back(dut):
    dut._log.info("Start triangle_hit_back")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_TRIANGLE_HIT_BACK)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_TRIANGLE_HIT_BACK, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    # 69 (BV) + 265 (Tri back) + ~2–5 (FSM)
    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(350):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)
       
    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results  
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_triangle_miss(dut):
    dut._log.info("Start triangle_miss")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    # Build triangle scene with one BV
    sram = MockSRAM(dut, "FIXED", TEST_TRIANGLE_MISS)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_TRIANGLE_MISS, pulse_start=False)
    
    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0
    
    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    # 69 (BV) + 66 (Tri stage 1) + 3 or 19 (Ground) + ~5 (FSM)
    seen_active = False
    seen_checkout = False
    completed = False

    for _ in range(170):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results  
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

#--------------------- GROUND TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_ground_hit(dut):
    dut._log.info("Start ground_hit")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_GROUND_HIT)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_GROUND_HIT, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    seen_active = False
    seen_checkout = False
    completed = False

    # BV skip (46 or 67) + 22 (Ground hit) + ~5 (FSM)
    for _ in range(140):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_ground_miss(dut):
    dut._log.info("Start ground_miss")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_GROUND_MISS)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_GROUND_MISS, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0

    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0

    seen_active = False
    seen_checkout = False
    completed = False

    # BV skip (46 or 67) + 3 or 22 (Sky/clamp) + ~5 (FSM)
    for _ in range(110):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)

    assert completed
    assert seen_active
    assert seen_checkout

    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0

    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

#--------------------- BEST HIT TESTS ---------------------#
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_closest_wins(dut):
    dut._log.info("Start closest_wins")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_CLOSEST_WINS)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_CLOSEST_WINS, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0
    
    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    seen_active = False
    seen_checkout = False
    completed = False
    
    # BV inside (42) + 2x Sphere outside hit (94 + 94) + 3 (Sky) + ~5 (FSM) = 238
    for _ in range(250):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)
    
    assert completed
    assert seen_active
    assert seen_checkout
    
    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0
    
    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)
    
@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_multi_bv(dut):
    dut._log.info("Start multi_bv")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_MULTI_BV)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_MULTI_BV, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0
    
    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    seen_active = False
    seen_checkout = False
    completed = False
    
    # 2x BV inside (42 + 42) + 2x Sphere outside hit (94 + 94) + 3 (Sky) + ~5 (FSM) = 282 
    for _ in range(310):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)
    
    assert completed
    assert seen_active
    assert seen_checkout
    
    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0
    
    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

@cocotb.test(timeout_time=5, timeout_unit="sec")
async def test_object_on_surface(dut):
    dut._log.info("Start object_on_surface")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())
    await _reset_dut(dut)

    sram = MockSRAM(dut, "FIXED", TEST_OBJECT_ON_SURFACE)
    cocotb.start_soon(sram.run("FIXED"))
    rtu = MOCK_RTU(dut, sram.bv_num, "FIXED")
    ray_origin, ray_dir = await rtu.init_request("FIXED", TEST_OBJECT_ON_SURFACE, pulse_start=False)

    # Start pulse
    dut.start.value = 1
    await ClockCycles(dut.clk, 1)
    dut.start.value = 0
    
    # state_q starts with S_RTU_LOAD
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 1
    assert int(dut.done.value) == 0
    
    seen_active = False
    seen_checkout = False
    completed = False
    
    # BV inside (42) + Sphere on-surface/inside exit (100) + 3 (Sky) + ~5 (FSM) = 150 
    for _ in range(180):
        if int(dut.done.value) == 1:
            completed = True
            break
        if int(dut.state_q.value) == 2:
            seen_active = True
        if int(dut.state_d.value) == 3:
            seen_checkout = True
        await ClockCycles(dut.clk, 1)
    
    assert completed
    assert seen_active
    assert seen_checkout
    
    # state_q ends with S_IDLE
    await ClockCycles(dut.clk, 1)
    assert int(dut.state_q.value) == 0
    
    # Verify results
    expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
    _assert_full_result(expected_result, dut)

#--------------------- RANDOM TEST DRAFT ---------------------#
def _stop_task(task):
    if task is None:
        return
    if hasattr(task, "kill"):
        task.kill()
    elif hasattr(task, "cancel"):
        task.cancel()

async def _run_random_mixed_scene(dut, iteration):
    random_mode = "RANDOM"
    await _reset_dut(dut)

    sram = MockSRAM(dut, random_mode)
    rtu = MOCK_RTU(dut, sram.bv_num, random_mode, start_macro=False)

    sram_task = cocotb.start_soon(sram.run(random_mode))
    rtu_task = cocotb.start_soon(rtu.run(random_mode))

    try:
        ray_origin, ray_dir = await rtu.init_request(random_mode, pulse_start=False)
        max_cycles, sphere_count, triangle_count = _random_cycle_limit(sram.sram, sram.bv_num)
        dut._log.info("Random scene %d: bv_num=%d spheres=%d triangles=%d max_cycles=%d",
                      iteration, sram.bv_num, sphere_count, triangle_count, max_cycles,)

        dut.start.value = 1
        await ClockCycles(dut.clk, 1)
        dut.start.value = 0

        await ClockCycles(dut.clk, 1)
        assert int(dut.state_q.value) == 1
        assert int(dut.done.value) == 0

        seen_active = False
        seen_checkout = False
        completed = False

        for _ in range(max_cycles):
            if int(dut.done.value) == 1:
                completed = True
                break
            if int(dut.state_q.value) == 2:
                seen_active = True
            if int(dut.state_d.value) == 3:
                seen_checkout = True
            await ClockCycles(dut.clk, 1)

        assert completed, "Random mixed scene timed out"
        assert seen_active
        assert seen_checkout

        await ClockCycles(dut.clk, 1)
        assert int(dut.state_q.value) == 0

        expected_result = compute_expected_result(sram.sram, (ray_origin, ray_dir), sram.bv_num)
        _assert_full_result(expected_result, dut)
    finally:
        _stop_task(rtu_task)
        _stop_task(sram_task)


@cocotb.test(timeout_time=60, timeout_unit="sec")
async def test_random_mixed(dut):
    dut._log.info("Start random_mixed: 10 random scenes")
    clock = Clock(dut.clk, 10, units="us")
    cocotb.start_soon(clock.start())

    for iteration in range(10):
        await _run_random_mixed_scene(dut, iteration)